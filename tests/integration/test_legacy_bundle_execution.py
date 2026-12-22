"""旧策略只读事实保留；当前受理、回放及既有队列执行均在外部I/O前拒绝。"""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from test_core import core as core
from test_core import evaluation

from agent_platform.adapters.connectors.base import ConnectorRegistry, ConnectorResult
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.policies.compiler import content_digest
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.runs.models import Run, RunSnapshot, RunStatus
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class CountSource:
    """统计真实执行入口是否触达外部连接器，不替代受理或持久化。"""

    def __init__(self):
        self.calls = 0

    async def fetch(self, request, context):
        self.calls += 1
        return ConnectorResult(value={"count": 42})


def legacy_bundle():
    """独立旧fixture只作不可变历史，不经当前模型补字段。"""
    return json.loads(Path("tests/fixtures/legacy_policy_bundle.json").read_text())


@pytest.fixture
async def legacy(core):
    database, settings, actor = core
    raw = legacy_bundle()
    original_digest = content_digest(raw)
    run_id = new_id()
    async with database.sessions.begin() as session:
        policy = Policy(
            tenant_id=actor.tenant_id, name="历史只读策略", scenario=new_id(), active_version=1
        )
        session.add(policy)
        await session.flush()
        change = Change(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            bundle=raw,
            content_digest=original_digest,
            created_by=actor.internal_id,
            status=ChangeStatus.PUBLISHED,
        )
        session.add(change)
        await session.flush()
        session.add(
            PolicyVersion(
                tenant_id=actor.tenant_id,
                policy_id=policy.id,
                version=1,
                bundle=raw,
                content_digest=original_digest,
                change_id=change.id,
            )
        )
        history = Run(
            uid=run_id,
            tenant_id=actor.tenant_id,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            kind="SIMULATION",
            mode="SIMULATION",
            scenario="old-simulation",
            request_id=new_id(),
            input_digest=content_digest({}),
            policy_id=policy.id,
            policy_version=1,
            bundle=raw,
            bundle_digest=original_digest,
            inputs={},
            result={"count": 42},
            status=RunStatus.SUCCEEDED,
            deadline=utcnow(),
            as_of_time=utcnow(),
            next_attempt_at=utcnow(),
        )
        session.add(history)
        await session.flush()
        session.add(
            RunSnapshot(
                run_id=history.id,
                snapshot_key="legacy-consumed",
                attempt=1,
                payload={"value": {"count": 42}, "status": "OK"},
            )
        )
    runtime = Runtime(database, settings)
    source = CountSource()
    runtime.policy_runner = PolicyRunner(ConnectorRegistry({"http": source}))
    try:
        yield policy, raw, original_digest, run_id, runtime, source
    finally:
        await runtime.close()


@pytest.mark.parametrize("kind", ["RULE", "SIMULATION", "REPLAY"])
async def test_generic_old_snapshot_rejected_before_new_run(core, legacy, kind):
    database, settings, actor = core
    policy, raw, original_digest, run_id, _, source = legacy
    runs = RunService(database, settings)
    with pytest.raises(DomainError) as rejected:
        await runs.submit_generic(
            GenericRunCommand(
                business_id="validation-business"
                if kind in {"RULE", "SIMULATION", "REPLAY"}
                else None,
                kind=kind,
                scenario=policy.scenario,
                request_id=new_id(),
                snapshot=raw,
                payload={},
                policy_id=policy.uid,
                policy_version=1,
            ),
            actor,
        )
    assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    assert source.calls == 0
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 1
        )
        history = await session.scalar(select(Run).where(Run.uid == run_id))
        assert history.bundle == raw and history.bundle_digest == original_digest
        snapshot = await session.scalar(select(RunSnapshot).where(RunSnapshot.run_id == history.id))
        assert "evidence_schema_version" not in snapshot.payload


async def test_old_online_simulation_and_replay_refuse_without_rewriting_history(core, legacy):
    database, settings, actor = core
    policy, raw, original_digest, source_id, runtime, source = legacy
    with pytest.raises(DomainError) as rejected:
        await RunService(database, settings).submit(evaluation(policy.scenario), actor)
    assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    async with database.sessions() as session:
        candidate_uid = await session.scalar(
            select(Change.uid).where(Change.policy_id == policy.id)
        )
    assert candidate_uid is not None
    with pytest.raises(DomainError) as simulation_rejected:
        await SimulationService(database, settings, runtime.policy_runner).evaluate(
            SimulationTarget(id=candidate_uid, policy_id=policy.uid, bundle=raw, revision=1),
            {},
            actor,
            business_id="validation-business",
        )
    assert simulation_rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    with pytest.raises(DomainError) as replay_rejected:
        await ReplayService(database, settings).evaluate(
            ReplayCommand(source_run_id=source_id, idempotency_key=new_id()), actor
        )
    assert replay_rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    old = await RunService(database, settings).get(source_id, actor)
    assert old.bundle == raw and old.bundle_digest == original_digest
    assert old.result == {"count": 42} and source.calls == 0


async def test_preexisting_queued_old_run_fails_before_external_fetch(core, legacy):
    database, settings, actor = core
    policy, raw, original_digest, _, runtime, source = legacy
    identifier = new_id()
    async with database.sessions.begin() as session:
        session.add(
            Run(
                uid=identifier,
                tenant_id=actor.tenant_id,
                client_id=actor.internal_id,
                actor_id=actor.internal_id,
                kind="RULE",
                mode="ONLINE",
                scenario=policy.scenario,
                request_id=new_id(),
                input_digest=content_digest({}),
                policy_id=policy.id,
                policy_version=1,
                bundle=raw,
                bundle_digest=original_digest,
                inputs={},
                permissions=sorted(actor.permissions),
                deadline=utcnow() + timedelta(seconds=30),
                as_of_time=utcnow(),
                next_attempt_at=utcnow(),
            )
        )
    await WorkerExecutor(database, settings, runtime).execute(identifier)
    row = await RunService(database, settings).get(identifier, actor)
    assert row.status == RunStatus.FAILED
    assert row.error["code"] == "POLICY_CONTRACT_UNSUPPORTED"
    assert row.bundle == raw and row.bundle_digest == original_digest
    assert source.calls == 0
