"""真实 MySQL 的领取环境、过期诊断和终态竞争；旧 token 不能写迟到结果。"""

import asyncio
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta
from importlib.metadata import version

import pytest
from sqlalchemy import select, update
from test_core import bundle as current_policy_fixture
from test_core import core as core
from test_core import isolated_recovery_sweep as isolated_recovery_sweep

from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.runs.models import Run, RunAttempt, RunStatus
from agent_platform.modules.runs.schemas import CompleteRunCommand, GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.orchestration.policy_runner import EvaluationError
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def accepted(core, kind="SIMULATION"):
    database, settings, actor = core
    runs = RunService(database, settings)
    row = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business" if kind in {"RULE", "SIMULATION", "REPLAY"} else None,
            kind=kind,
            request_id=new_id(),
            scenario="attempt.evidence",
            payload={},
            snapshot={} if kind == "AGENT" else current_policy_fixture(),
        ),
        actor,
    )
    return runs, row


async def set_expired(database, run_id):
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run_id)
            .values(
                deadline=utcnow() - timedelta(seconds=1),
                lease_until=utcnow() - timedelta(seconds=1),
            )
        )


async def test_environment_is_captured_by_each_claim_process(core):
    database, settings, actor = core
    runs, row = await accepted(core)
    first = await runs.claim(row.uid, kind="SIMULATION")
    assert first is not None
    async with database.sessions() as session:
        attempt = await session.scalar(select(RunAttempt).where(RunAttempt.run_id == row.id))
        recorded = dict(attempt.environment)
    assert recorded["python_version"] == sys.version.split()[0]
    assert recorded["packages"]["zen-engine"] == version("zen-engine")
    assert recorded["bundle_digest"] == first.bundle_digest
    await runs.fail(first, DomainError("SOURCE_UNAVAILABLE", "合成临时失败"), retryable=True)
    async with database.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == row.id).values(next_attempt_at=utcnow()))
    # 第二次领取真实发生于另一个 Python 进程，不把 API/父进程环境冒充执行者。
    script = """
import asyncio, sys
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.runs.service import RunService
async def main():
    settings=Settings()
    database=Database(settings)
    try:
        claim=await RunService(database,settings).claim(sys.argv[1],kind="SIMULATION")
        assert claim is not None
    finally:
        await database.close()
asyncio.run(main())
"""
    process = await asyncio.to_thread(
        subprocess.run, [sys.executable, "-c", script, row.uid], capture_output=True, timeout=30
    )
    assert process.returncode == 0, "独立领取进程失败"
    async with database.sessions() as session:
        attempts = (
            await session.scalars(
                select(RunAttempt).where(RunAttempt.run_id == row.id).order_by(RunAttempt.attempt)
            )
        ).all()
    assert len(attempts) == 2
    assert attempts[0].environment == recorded
    assert attempts[1].environment["process_id"] != recorded["process_id"]
    assert attempts[0].failure_evidence["error"]["code"] == "SOURCE_UNAVAILABLE"


@pytest.mark.parametrize("control_first", [False, True])
async def test_expired_failure_diagnostics_are_bounded_and_cannot_replace_terminal(
    isolated_recovery_sweep, control_first
):
    core = isolated_recovery_sweep
    database, settings, actor = core
    runs, row = await accepted(core)
    runs.settings = settings.model_copy(update={"payload_max_bytes": 1024})
    claim = await runs.claim(row.uid, kind="SIMULATION")
    assert claim is not None
    await set_expired(database, row.id)
    trace = [
        {
            "node_id": "slow",
            "status": "ERROR",
            "error_code": "CANCELLED",
            "output": {"large": "x" * 10000},
        }
    ]
    error = EvaluationError("DEADLINE_EXCEEDED", "总时间耗尽", trace)
    with pytest.raises(DomainError, match="执行令牌已失效"):
        await runs.fail(claim, error)
    if control_first:
        await runs.recover_due()
    before = await runs.get(row.uid, actor)
    assert await runs.expire_owned(claim, error)
    current = await runs.get(row.uid, actor)
    assert current.status == RunStatus.TIMED_OUT
    assert current.error["code"] == "DEADLINE_EXCEEDED"
    assert current.error["trace_truncated"] is True
    assert current.result is None
    assert current.trace[0]["node_id"] == "slow"
    assert "output" not in current.trace[0]
    if control_first:
        assert current.completed_at == before.completed_at
    assert not await runs.expire_owned(claim, EvaluationError("OTHER", "不可覆盖", []))
    with pytest.raises(DomainError, match="执行令牌已失效"):
        await runs.complete(
            claim,
            CompleteRunCommand(
                result={"decision": "PASS"}, trace=[], bundle_digest=claim.bundle_digest
            ),
        )


@pytest.mark.parametrize("terminal", ["cancel", "complete"])
async def test_timeout_evidence_cannot_overwrite_cancel_or_success(core, terminal):
    database, settings, actor = core
    runs, row = await accepted(core)
    claim = await runs.claim(row.uid, kind="SIMULATION")
    assert claim is not None
    if terminal == "cancel":
        await runs.cancel(row.uid, actor)
    else:
        await runs.complete(
            claim,
            CompleteRunCommand(result={"score": 7}, trace=[], bundle_digest=claim.bundle_digest),
        )
    original = await runs.get(row.uid, actor)
    await set_expired(database, row.id)
    assert not await runs.expire_owned(claim, EvaluationError("DEADLINE_EXCEEDED", "迟到", []))
    current = await runs.get(row.uid, actor)
    assert (current.status, current.result, current.completed_at) == (
        original.status,
        original.result,
        original.completed_at,
    )


async def test_timeout_evidence_rejects_wrong_token_and_previous_attempt(core):
    database, settings, actor = core
    runs, row = await accepted(core)
    first = await runs.claim(row.uid, kind="SIMULATION")
    assert first is not None
    await runs.fail(first, DomainError("SOURCE_UNAVAILABLE", "临时"), retryable=True)
    async with database.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == row.id).values(next_attempt_at=utcnow()))
    second = await runs.claim(row.uid, kind="SIMULATION")
    assert second is not None
    await set_expired(database, row.id)
    error = EvaluationError("DEADLINE_EXCEEDED", "迟到", [])
    assert not await runs.expire_owned(first, error)
    wrong = replace(second, context=replace(second.context, attempt_token="invalid"))
    assert not await runs.expire_owned(wrong, error)
    other_tenant = replace(second, context=replace(second.context, tenant_id="foreign"))
    assert not await runs.expire_owned(other_tenant, error)
    assert await runs.expire_owned(second, error)


@pytest.mark.parametrize("path", ["claim", "dispatch"])
async def test_queued_deadline_has_explicit_error_without_fake_environment(isolated_recovery_sweep, path):
    core = isolated_recovery_sweep
    database, settings, actor = core
    runs, row = await accepted(core)
    await set_expired(database, row.id)
    if path == "claim":
        assert await runs.claim(row.uid, kind="SIMULATION") is None
    else:
        assert row.uid not in await runs.dispatchable(kind="SIMULATION")
    current = await runs.get(row.uid, actor)
    assert current.status == RunStatus.TIMED_OUT
    assert current.error["code"] == "DEADLINE_EXCEEDED"
    assert current.result is None
    async with database.sessions() as session:
        assert await session.scalar(select(RunAttempt).where(RunAttempt.run_id == row.id)) is None


async def test_agent_claim_also_records_actual_environment(core):
    database, settings, actor = core
    runs, row = await accepted(core, kind="AGENT")
    assert await runs.claim(row.uid, kind="AGENT") is not None
    async with database.sessions() as session:
        attempt = await session.scalar(select(RunAttempt).where(RunAttempt.run_id == row.id))
        assert attempt.environment["packages"]["deepagents"] == version("deepagents")
        assert attempt.environment["packages"]["langgraph-checkpoint-mysql"] == version(
            "langgraph-checkpoint-mysql"
        )


@pytest.mark.parametrize("entrypoint", ["worker", "simulation"])
async def test_real_runner_timeout_is_persisted_by_both_entrypoints(core, entrypoint):
    """真实 Runner deadline + MySQL，慢源替身只制造等待，不替代运行服务与状态机。"""
    from agent_platform.adapters.connectors.base import ConnectorRegistry, ConnectorResult
    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.entrypoints.worker.execution import WorkerExecutor
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
    from agent_platform.orchestration.policy_runner import PolicyRunner

    class SlowSource:
        async def fetch(self, request, context):
            await asyncio.sleep(5)
            return ConnectorResult(value={"count": 1})

    database, original_settings, actor = core
    settings = original_settings.model_copy(update={"run_lease_seconds": 1})
    runner = PolicyRunner(ConnectorRegistry({"http": SlowSource()}))
    fixed_bundle = {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "source", "kind": "data", "config": {"operation_ref": "slow"}},
                {"id": "output", "kind": "output", "bindings": {"count": "nodes.source.count"},
                 "config": {"input_schema": {"type": "object", "properties": {"count": {"type": "integer", "x-feature-unit": "count"}}}}},
            ]
        },
        "operations": {"slow": {"connection_ref": "http", "path": "/slow", "outputs": {"count": "count"},
            "features": {"count": {"value_schema": {"type": "integer"}, "unit": "count",
                "window": {"kind": "none"}, "missing": "fail",
                "freshness": {"kind": "bounded", "max_age_seconds": 60},
                "temporal": {"kind": "source", "event_time_path": "event_time",
                    "available_at_path": "available_at", "watermark_path": "watermark"}}}}},
        "connections": {
            "http": {
                "id": "http",
                "revision": 1,
                "kind": "http",
                "config": {"base_url": "http://fixture.test"},
            }
        },
    }
    if entrypoint == "simulation":
        async with database.sessions() as session:
            policy = await RuleService(session, settings).create_policy(
                CreatePolicyCommand(name="超时模拟验证策略", scenario=new_id()), actor
            )
            policy_id = policy.uid
        async with database.sessions() as session:
            from agent_platform.modules.changes.schemas import CreateChangeCommand
            candidate = await RuleService(session, settings).create(policy_id, CreateChangeCommand(bundle=fixed_bundle), actor)
        target = SimulationTarget(id=candidate.uid, policy_id=policy_id, bundle=fixed_bundle)
        with pytest.raises(DomainError):
            await SimulationService(database, settings, runner).evaluate(target, {}, actor, business_id="validation-business")
        async with database.sessions() as session:
            row = await session.scalar(select(Run).where(Run.candidate_change_id == candidate.id))
    else:
        row = await RunService(database, settings).submit_generic(
            GenericRunCommand(
                business_id="validation-business",
                kind="SIMULATION",
                request_id=new_id(),
                scenario="worker.timeout",
                payload={},
                snapshot=fixed_bundle,
                deadline_seconds=1,
            ),
            actor,
        )
        runtime = Runtime(database, settings)
        runtime.policy_runner = runner
        try:
            await WorkerExecutor(database, settings, runtime).execute(row.uid, kind="SIMULATION")
        finally:
            await runtime.close()
        row = await RunService(database, settings).get(row.uid, actor)
    assert row.status == RunStatus.TIMED_OUT
    assert row.error["code"] == "DEADLINE_EXCEEDED"
    assert row.result is None
    assert row.trace[0]["node_id"] == "source"
    assert row.trace[0]["status"] == "ERROR"
    async with database.sessions() as session:
        attempt = await session.scalar(select(RunAttempt).where(RunAttempt.run_id == row.id))
    assert attempt.status == RunStatus.TIMED_OUT
    assert attempt.failure_evidence["trace"][0]["node_id"] == "source"


async def test_dual_run_identity_must_match_before_snapshot_or_terminal_write(core):
    """数字父键和公开UUID必须指向同一运行，持有token也不能混写其他公开上下文。"""
    from agent_platform.modules.runs.snapshots import DbSnapshotStore

    _, _, _ = core
    runs, row = await accepted(core)
    claim = await runs.claim(row.uid, kind="SIMULATION")
    assert claim is not None and claim.internal_id == row.id and claim.run_id == row.uid
    corrupt = replace(claim, run_id=new_id())
    with pytest.raises(DomainError) as rejected:
        await DbSnapshotStore(runs.database, corrupt).put("fixed", {"value": 1})
    assert rejected.value.code == "STALE_ATTEMPT"
    await DbSnapshotStore(runs.database, claim).put("fixed", {"value": 1})
    assert await DbSnapshotStore(runs.database, claim).get("fixed") == {"value": 1}
    with pytest.raises(DomainError) as malformed:
        await runs.get("123", core[2])
    assert malformed.value.status_code == 404


async def test_generic_candidate_reference_cannot_cross_policy_within_tenant(core):
    """各父键独立存在不能证明归属；接受层同时核对候选与策略完整关系。"""
    from agent_platform.modules.changes.schemas import CreateChangeCommand

    database, settings, actor = core
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        left = await rules.create_policy(CreatePolicyCommand(name="候选父策略", scenario=new_id()), actor)
        right = await rules.create_policy(CreatePolicyCommand(name="另一策略", scenario=new_id()), actor)
        candidate = await rules.create(left.uid, CreateChangeCommand(bundle=current_policy_fixture()), actor)
    command = GenericRunCommand(kind="SIMULATION", mode="SIMULATION", request_id=new_id(),
        business_id="validation-business", scenario="candidate-parent", policy_id=right.uid,
        candidate_change_id=candidate.uid, candidate_revision=1, snapshot=candidate.bundle, payload={})
    with pytest.raises(DomainError) as rejected:
        await RunService(database, settings).submit_generic(command, actor)
    assert rejected.value.code == "POLICY_CONTEXT_MISMATCH"
    async with database.sessions() as session:
        assert await session.scalar(select(Run.id).where(Run.tenant_id == actor.tenant_id, Run.request_id == command.request_id)) is None
