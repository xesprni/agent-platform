"""实际 MySQL 接受/领取与源连接池验证同步、补投路径的分析配额隔离。"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.engine import make_url
from test_core import core as core

from agent_platform.adapters.connectors.base import (
    ConnectorRegistry,
    ConnectorResult,
    DataConnector,
    FetchRequest,
)
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.compiler import PreparedPlan
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject, PolicyBundle
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService
from agent_platform.orchestration.policy_runner import EvaluationOutcome, PolicyRunner
from agent_platform.shared.contracts import ExecutionContext, SnapshotStore

pytestmark = pytest.mark.integration


class ObservedConnector:
    """记录真实连接器入参，仍委托实际 SQLConnector、PoolRegistry 与 MySQL 执行。"""

    def __init__(self, delegate: DataConnector) -> None:
        self.delegate = delegate
        self.workloads: list[str] = []

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        self.workloads.append(context.workload)
        return await self.delegate.fetch(request, context)


@pytest.fixture
async def workload_environment(core) -> AsyncIterator[tuple]:
    database, settings, actor = core
    url = make_url(settings.database_url)
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        registered = await connections.create(
            CreateConnectionCommand(
                name="workload-source",
                kind="sql",
                config=ConnectionConfig(
                    host=url.host, port=url.port, database=url.database, tls=False
                ),
                credential=CredentialInput(username=url.username, password=url.password),
            ),
            actor,
        )
        snapshot = await connections.snapshot(str(registered["id"]), 1, actor)
    bundle = PolicyBundle.model_validate(
        {
            "schema_version": 2,
            "connections": {"source": snapshot.model_dump(mode="json")},
            "operations": {
                "lookup": {
                    "connection_ref": "source",
                    "query": "SELECT :amount AS amount, '2026-10-23T00:00:00Z' AS event_time, '2026-10-23T00:00:00Z' AS available_at, '2026-10-23T00:00:00Z' AS watermark",
                    "outputs": {"amount": "rows.0.amount"},
                    "features": {"amount": {
                        "value_schema": {"type": "integer"}, "unit": "count",
                        "window": {"kind": "none"}, "missing": "fail",
                        "freshness": {"kind": "bounded", "max_age_seconds": 31536000},
                        "temporal": {"kind": "source", "event_time_path": "rows.0.event_time",
                                     "available_at_path": "rows.0.available_at", "watermark_path": "rows.0.watermark"},
                    }},
                }
            },
            "graph": {
                "nodes": [
                    {
                        "id": "data",
                        "kind": "data",
                        "config": {"operation_ref": "lookup"},
                        "bindings": {"amount": "request.amount"},
                    },
                    {"id": "out", "kind": "output", "bindings": {"amount": "nodes.data.amount"},
                     "config": {"input_schema": {"type": "object", "properties": {
                         "amount": {"type": "integer", "x-feature-unit": "count"}}}}},
                ]
            },
        }
    ).model_dump(mode="json")
    runtime = Runtime(database, settings)
    observed = ObservedConnector(runtime.connectors.get("sql"))
    runtime.policy_runner = PolicyRunner(ConnectorRegistry({"sql": observed}))
    try:
        yield database, settings, actor, runtime, observed, bundle
    finally:
        await runtime.close()


@pytest.mark.parametrize("background", [False, True], ids=["inline", "redelivery-worker"])
@pytest.mark.parametrize(
    ("mode", "workload"),
    [("SIMULATION", "rule.online"), ("AGENT_SIMULATION", "agent.analysis")],
)
async def test_simulation_connector_and_actual_pool_use_authoritative_workload(
    workload_environment, background: bool, mode: str, workload: str
):
    database, settings, actor, runtime, observed, bundle = workload_environment
    runs = RunService(database, settings)
    run = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            mode=mode,
            request_id=new_id(),
            scenario="workload-test",
            payload={"amount": 42, "workload": "untrusted.payload"},
            snapshot=bundle,
        ),
        actor,
    )
    if background:
        await WorkerExecutor(database, settings, runtime).execute(run.uid, "SIMULATION")
    else:
        await SimulationService(database, settings, runtime.policy_runner).execute(run.uid, actor)
    final = await runs.get(run.uid, actor)
    assert final.status == RunStatus.SUCCEEDED, final.error
    assert final.result == {"amount": 42}
    assert observed.workloads == [workload]
    pools = runtime.pools.snapshots(tenant_id=actor.tenant_id)
    assert len(pools) == 1 and pools[0].workload == workload
    assert pools[0].source_calls == 1 and pools[0].leases == 0


@pytest.mark.parametrize("background", [False, True], ids=["inline", "redelivery-worker"])
@pytest.mark.parametrize(
    ("source_mode", "replay_mode", "workload"),
    [
        ("SIMULATION", "SNAPSHOT_REPLAY", "rule.replay"),
        ("AGENT_SIMULATION", "AGENT_REPLAY", "agent.analysis"),
    ],
)
async def test_replay_preserves_claim_workload_and_never_fetches_external_data(
    workload_environment,
    monkeypatch,
    background: bool,
    source_mode: str,
    replay_mode: str,
    workload: str,
):
    database, settings, actor, runtime, observed, bundle = workload_environment
    runs = RunService(database, settings)
    source = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            mode=source_mode,
            request_id=new_id(),
            scenario="workload-source",
            payload={"amount": 17},
            snapshot=bundle,
        ),
        actor,
    )
    await SimulationService(database, settings, runtime.policy_runner).execute(source.uid, actor)
    actual_evaluate = PolicyRunner.evaluate
    replay_contexts: list[ExecutionContext] = []

    async def observe_replay(
        runner: PolicyRunner,
        plan: PreparedPlan,
        inputs: JsonObject,
        context: ExecutionContext,
        snapshots: SnapshotStore,
    ) -> EvaluationOutcome:
        replay_contexts.append(context)
        return await actual_evaluate(runner, plan, inputs, context, snapshots)

    monkeypatch.setattr(PolicyRunner, "evaluate", observe_replay)
    if background:
        replay = await runs.submit_generic(
            GenericRunCommand(
                business_id="validation-business",
                kind="REPLAY",
                mode=replay_mode,
                request_id=new_id(),
                scenario="snapshot-replay",
                payload={"source_run_id": source.uid},
                snapshot=bundle,
            ),
            actor,
        )
        await WorkerExecutor(database, settings, runtime).execute(replay.uid, "REPLAY")
        result = await runs.get(replay.uid, actor)
        assert result.status == RunStatus.SUCCEEDED, result.error
        assert result.result == {"amount": 17}
    else:
        report = await ReplayService(database, settings).evaluate(
            ReplayCommand(source_run_id=source.uid, idempotency_key=new_id()), actor
        )
        assert report["status"] == RunStatus.SUCCEEDED, report
        assert report["result"] == {"amount": 17}
    assert len(replay_contexts) == 1
    assert replay_contexts[0].workload == workload
    assert len(observed.workloads) == 1  # 唯一外部查询是原模拟；回放只消费已存证据。
    assert sum(pool.source_calls for pool in runtime.pools.snapshots()) == 1


@pytest.mark.parametrize("mode", ["CHAT", "ANALYSIS"])
async def test_agent_claim_already_uses_analysis_workload_without_worker_override(core, mode: str):
    database, settings, actor = core
    runs = RunService(database, settings)
    run = await runs.submit_generic(
        GenericRunCommand(
            kind="AGENT",
            mode=mode,
            request_id=new_id(),
            scenario="agent-workload",
            payload={"workload": "rule.online"},
            snapshot={},
        ),
        actor,
    )
    claim = await runs.claim(run.uid, kind="AGENT")
    assert claim is not None and claim.context.workload == "agent.analysis"


async def test_published_rule_still_uses_online_connector_and_pool(workload_environment):
    """通过正式发布和线上接受路径验证既有线上配额不受 Agent 隔离修复影响。"""
    from datetime import UTC, datetime

    from agent_platform.modules.changes.schemas import (
        CreateChangeCommand,
        CreatePolicyCommand,
        PublishCommand,
        RevisionCommand,
    )
    from agent_platform.modules.changes.service import RuleService
    from agent_platform.modules.runs.schemas import EvaluationCommand

    database, settings, actor, runtime, observed, bundle = workload_environment
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="线上配额", scenario=new_id()), actor
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle), actor)
        revision = RevisionCommand(expected_revision=1)
        await rules.check(change.uid, revision, actor)
        await rules.submit_review(change.uid, revision, actor)
        await rules.approve(change.uid, revision, actor)
        await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
    runs = RunService(database, settings)
    run = await runs.submit(
        EvaluationCommand(
            business_id="validation-business",
            request_id=new_id(),
            scenario=policy.scenario,
            subject_id="subject",
            event_time=datetime.now(UTC),
            data={"amount": 23},
        ),
        actor,
    )
    await WorkerExecutor(database, settings, runtime).execute(run.uid)
    final = await runs.get(run.uid, actor)
    assert final.status == RunStatus.SUCCEEDED, final.error
    assert final.result == {"amount": 23}
    assert observed.workloads == ["rule.online"]
    assert [pool.workload for pool in runtime.pools.snapshots()] == ["rule.online"]
