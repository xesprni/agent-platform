"""本机真实 MySQL 历史网关：固定回放、权限、触发事实和恢复回执。"""

import asyncio
import os
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select, update
from sqlalchemy.engine import make_url
from test_core import bundle, current_numeric_source_fixture

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.models import AgentProfile, AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tools.history import AgentHistoryGateway
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    UpdateScheduleCommand,
)
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass(frozen=True, kw_only=True)
class HistoryGatewayCase:
    """每例独立租户，源模拟和父运行均经正式应用服务接受。"""

    database: Database
    settings: Settings
    actor: Actor
    config: AgentConfig
    claim: RunClaim
    source_id: str
    policy_id: str
    candidate_id: str
    candidate_digest: str
    arguments: dict

    def gateway(self) -> AgentHistoryGateway:
        return AgentHistoryGateway(self.database, self.settings)


@pytest.fixture
async def history_gateway_case():
    settings = Settings()
    url = make_url(settings.database_url)
    if settings.database_engine == "sqlserver":
        # 显式绑定容器内回环测试库，不能以 DSN 或其他实例代替。
        assert url.drivername == "mssql+aioodbc" and url.host == "127.0.0.1"
        assert url.port == 1433 and url.database == os.environ["AGENT_PLATFORM_TEST_SQLSERVER_DATABASE"]
        assert url.database.startswith("ap_") and "dsn" not in url.query
    else:
        assert url.drivername == "mysql+asyncmy"
        assert url.host in {"127.0.0.1", "::1"} and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306")) and not url.query
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"history-gateway-{new_id()}", username="history-gateway", permissions=frozenset(item.value for item in Permission)))
    try:
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="历史工具合成策略", scenario=new_id()), actor
            )
            candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle(2)), actor)
            policy_id, candidate_id, candidate_digest = (
                policy.uid,
                candidate.uid,
                candidate.content_digest,
            )
        async with database.sessions() as session:
            source_candidate = await RuleService(session, settings).create(policy_id, CreateChangeCommand(bundle=bundle(1)), actor)
        source = await SimulationService(database, settings, PolicyRunner()).evaluate(
            SimulationTarget(id=source_candidate.uid, policy_id=policy_id, bundle=bundle(1)), {}, actor, business_id="validation-business"
        )
        config = AgentConfig(
            tools=ScopedToolOptions(
                builtin=["history.list", "history.trace", "history.replay", "history.report"]
            ),
            permissions=ResourcePermissions(policy_ids=[policy_id]),
        )
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        parent = await accepted_agent_run(
            (database, settings, actor), config, scenario="history-gateway"
        )
        claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        now = datetime.now(UTC)
        arguments = {
            "policy_id": policy_id,
            "kind": "SIMULATION",
            "window": {
                "start": (now - timedelta(days=1)).isoformat(),
                "end": (now + timedelta(days=1)).isoformat(),
            },
        }
        yield HistoryGatewayCase(
            database=database,
            settings=settings,
            actor=actor,
            config=config,
            claim=claim,
            source_id=str(source["run_id"]),
            policy_id=policy_id,
            candidate_id=candidate_id,
            candidate_digest=candidate_digest,
            arguments=arguments,
        )
    finally:
        # 保留合成审计证据，关闭本例全部服务身份/计划，禁止后续后台误派发。
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False)
            )
            await session.execute(
                update(Schedule).where(Schedule.tenant_id == actor.tenant_id).values(enabled=False)
            )
        await database.close()


async def service_history_case(case: HistoryGatewayCase) -> HistoryGatewayCase:
    """为逐项权限撤销创建独立服务身份及真实父运行，保留普通人工账号的固定权限。"""
    actor = await persisted_actor(
        case.database,
        ActorFixtureOptions(
            tenant_id=case.actor.tenant_id, username="history-service", kind="service"
        ),
    )
    assert Permission.DATA_READ in actor.permissions
    parent = await accepted_agent_run(
        (case.database, case.settings, actor), case.config, scenario="history-service"
    )
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    return replace(case, actor=actor, claim=claim)


def replay_arguments(case: HistoryGatewayCase) -> dict:
    return {
        **case.arguments,
        "run_id": case.source_id,
        "candidate_change_id": case.candidate_id,
        "expected_candidate_revision": 1,
        "expected_candidate_digest": case.candidate_digest,
    }


async def test_history_list_trace_and_exact_replay_cache(history_gateway_case):
    case = history_gateway_case
    gateway = case.gateway()
    page = await gateway.run("history.list", case.arguments, "list", case.claim, case.config)
    assert [item["run_id"] for item in page["items"]] == [case.source_id]
    trace = await gateway.run(
        "history.trace",
        {**case.arguments, "run_id": case.source_id},
        "trace",
        case.claim,
        case.config,
    )
    assert trace["sample"]["run_id"] == case.source_id and trace["trace_available"]
    result = await gateway.run(
        "history.replay", replay_arguments(case), "replay", case.claim, case.config
    )
    assert result["status"] == "SUCCEEDED" and result["result"] == {"score": 2}
    assert result["source_result"] == {"score": 1} and result["behavior_changed"] is True
    assert result["receipt_status"] == "COMPLETED" and result["labels"]["accuracy"] is None
    async with case.database.sessions() as session:
        await RuleService(session, case.settings).save(
            case.candidate_id, SaveChangeCommand(expected_revision=1, bundle=bundle(3)), case.actor
        )
    repeated = await gateway.run(
        "history.replay", replay_arguments(case), "replay", case.claim, case.config
    )
    assert repeated == result
    with pytest.raises(DomainError) as changed:
        await gateway.run(
            "history.replay", replay_arguments(case), "new-replay", case.claim, case.config
        )
    assert changed.value.code == "REVISION_CONFLICT"
    with pytest.raises(DomainError) as conflict:
        await gateway.run(
            "history.list", {**case.arguments, "limit": 1}, "list", case.claim, case.config
        )
    assert conflict.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    async with case.database.sessions() as session:
        children = (
            await session.scalars(
                select(Run).where(Run.tenant_id == case.actor.tenant_id, Run.kind == "REPLAY")
            )
        ).all()
        assert len(children) == 1 and children[0].mode == "AGENT_REPLAY"


@pytest.mark.parametrize("revocation", ["identity", "permission", "profile", "private", "fence"])
async def test_history_cache_cannot_restore_revoked_access(history_gateway_case, revocation):
    case = history_gateway_case
    if revocation == "permission":
        case = await service_history_case(case)
    gateway = case.gateway()
    await gateway.run("history.list", case.arguments, "cached", case.claim, case.config)
    async with case.database.sessions.begin() as session:
        if revocation in {"identity", "permission"}:
            identity = await session.get(Identity, case.actor.internal_id)
            if revocation == "identity":
                identity.enabled = False
            else:
                identity.permissions = [
                    value for value in identity.permissions if value != Permission.DATA_READ
                ]
        elif revocation in {"profile", "private"}:
            profile = await session.scalar(select(AgentProfile).where(AgentProfile.uid == case.claim.bundle["profile_id"]))
            if revocation == "profile":
                profile.enabled = False
            else:
                profile.visibility, profile.owner_id = "private", (await persisted_actor(case.database, ActorFixtureOptions(tenant_id=case.actor.tenant_id, username=new_id()))).internal_id
        else:
            row = await session.get(Run, case.claim.internal_id)
            row.attempt_token = new_id()
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.list", case.arguments, "cached", case.claim, case.config)
    assert denied.value.code in {
        "IDENTITY_REVOKED",
        "FORBIDDEN",
        "AGENT_DISABLED",
        "AGENT_NOT_FOUND",
        "STALE_ATTEMPT",
    }


async def test_history_scope_and_same_policy_candidate_binding(history_gateway_case):
    case = history_gateway_case
    gateway = case.gateway()
    for arguments in (
        {**case.arguments, "policy_id": new_id()},
        {
            **case.arguments,
            "window": {"start": "2020-01-01T00:00:00Z", "end": "2020-01-02T00:00:00Z"},
        },
    ):
        with pytest.raises(DomainError) as denied:
            await gateway.run(
                "history.trace",
                {**arguments, "run_id": case.source_id},
                new_id(),
                case.claim,
                case.config,
            )
        assert denied.value.code in {"HISTORY_SCOPE_DENIED", "HISTORY_SAMPLE_NOT_FOUND"}
    context = {"policy_id": case.policy_id, "change_id": new_id(), "expected_revision": 1}
    bound = replace(case.claim, inputs={**case.claim.inputs, "policy_context": context})
    with pytest.raises(DomainError) as denied:
        await gateway.run(
            "history.replay", replay_arguments(case), "wrong-draft", bound, case.config
        )
    assert denied.value.code == "POLICY_CONTEXT_MISMATCH"
    narrower = replace(
        case.claim, inputs={**case.claim.inputs, "policy_context": {"policy_id": new_id()}}
    )
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.list", case.arguments, "narrow", narrower, case.config)
    assert denied.value.code == "HISTORY_SCOPE_DENIED"


async def test_pending_replay_resumes_original_child_after_candidate_edit(
    history_gateway_case, monkeypatch
):
    case = history_gateway_case
    gateway = case.gateway()
    original = gateway.replay.execute

    async def interrupted(run_id, actor):
        raise DomainError("TEST_INTERRUPTION", "接受后模拟进程中断", 409)

    monkeypatch.setattr(gateway.replay, "execute", interrupted)
    with pytest.raises(DomainError, match="接受后"):
        await gateway.run(
            "history.replay", replay_arguments(case), "pending", case.claim, case.config
        )
    async with case.database.sessions() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id)
        )
        child_id = receipt.result["run_id"]
        assert receipt.result["receipt_status"] == "PENDING"
        await RuleService(session, case.settings).save(
            case.candidate_id, SaveChangeCommand(expected_revision=1, bundle=bundle(99)), case.actor
        )
    monkeypatch.setattr(gateway.replay, "execute", original)
    report = await gateway.run(
        "history.replay", replay_arguments(case), "pending", case.claim, case.config
    )
    assert report["run_id"] == child_id and report["result"] == {"score": 2}
    assert report["candidate_revision"] == 1 and report["bundle_digest"] == case.candidate_digest


@pytest.mark.parametrize("action", ["revoke", "cancel"])
async def test_replay_late_results_do_not_commit_after_parent_access_changes(
    history_gateway_case, monkeypatch, action
):
    case = history_gateway_case
    gateway = case.gateway()
    original = gateway.replay.execute

    async def finish_then_invalidate(run_id, actor):
        report = await original(run_id, actor)
        if action == "cancel":
            await RunService(case.database, case.settings).cancel(case.claim.run_id, case.actor)
        else:
            async with case.database.sessions.begin() as session:
                identity = await session.get(Identity, case.actor.internal_id)
                identity.enabled = False
        return report

    monkeypatch.setattr(gateway.replay, "execute", finish_then_invalidate)
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.replay", replay_arguments(case), "late", case.claim, case.config)
    assert denied.value.code in {"IDENTITY_REVOKED", "STALE_ATTEMPT"}
    async with case.database.sessions() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id)
        )
        assert receipt.result["receipt_status"] == "PENDING"


async def test_replay_cancellation_closes_child_without_completed_receipt(
    history_gateway_case, monkeypatch
):
    case = history_gateway_case
    gateway = case.gateway()

    async def cancelled(run_id, actor):
        raise asyncio.CancelledError()

    monkeypatch.setattr(gateway.replay, "execute", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await gateway.run(
            "history.replay", replay_arguments(case), "cancel", case.claim, case.config
        )
    async with case.database.sessions() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id)
        )
        child = await session.scalar(select(Run).where(Run.uid == receipt.result["run_id"]))
        assert child.status == "CANCELLED" and receipt.result["receipt_status"] == "PENDING"


async def test_analysis_requires_real_trigger_and_keeps_accepted_window(history_gateway_case):
    case = history_gateway_case
    gateway = case.gateway()
    fake = replace(case.claim, mode="ANALYSIS")
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.list", case.arguments, "fake-trigger", fake, case.config)
    assert denied.value.code == "HISTORY_TRIGGER_REQUIRED"
    schedules = ScheduleService(case.database, case.settings)
    created = await schedules.create(
        CreateScheduleCommand(
            name="历史分析合成计划",
            target_kind="AGENT_ANALYSIS",
            schedule_type="interval",
            interval_seconds=3600,
            parameters={"profile_id": case.claim.bundle["profile_id"]},
        ),
        case.actor,
    )
    start = datetime.now(UTC) - timedelta(hours=1)
    end = datetime.now(UTC) + timedelta(minutes=1)
    triggered = await schedules.trigger(
        str(created["id"]),
        ManualTriggerCommand(
            idempotency_key=new_id(), window_start=start, window_end=end, reason="合成历史窗口验证"
        ),
        case.actor,
    )
    assert triggered["status"] == "ACCEPTED", triggered
    claim = await RunService(case.database, case.settings).claim(
        str(triggered["run_id"]), kind="AGENT"
    )
    assert claim is not None
    arguments = {**case.arguments, "window": {"start": start.isoformat(), "end": end.isoformat()}}
    page = await gateway.run("history.list", arguments, "accepted", claim, case.config)
    assert [item["run_id"] for item in page["items"]] == [case.source_id]
    await schedules.update(
        str(created["id"]),
        UpdateScheduleCommand(expected_revision=1, name="后续计划修订"),
        case.actor,
    )
    await schedules.set_enabled(str(created["id"]), False, case.actor)
    assert await gateway.run("history.list", arguments, "accepted", claim, case.config) == page
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.list", case.arguments, "outside-window", claim, case.config)
    assert denied.value.code == "HISTORY_SCOPE_DENIED"
    async with case.database.sessions.begin() as session:
        trigger = await session.scalar(select(ScheduleTrigger).where(ScheduleTrigger.uid == triggered["id"]))
        trigger.revision = 99999
    with pytest.raises(DomainError) as denied:
        await gateway.run("history.list", arguments, "accepted", claim, case.config)
    assert denied.value.code == "HISTORY_TRIGGER_REQUIRED"


async def test_history_replay_reuses_data_evidence_and_never_fetches_missing_snapshot(
    history_gateway_case,
    monkeypatch,
):
    """只有源采集器是计数替身；快照存取、回放与真实 ZEN 均走生产实现。"""
    from agent_platform.adapters.connectors import ConnectorRegistry, ConnectorResult
    from agent_platform.modules.runs.models import RunSnapshot

    case = history_gateway_case

    class OneSourceRead:
        calls = 0

        async def fetch(self, request, context):
            self.calls += 1
            return ConnectorResult(value={"rows": [{"amount": 42, "event_time": "2026-10-23T00:00:00Z", "available_at": "2026-10-23T00:00:00Z", "watermark": "2026-10-23T00:00:00Z"}]})

    collector = OneSourceRead()
    graph = {
        "connections": {
            "source": {
                "id": "isolated-history-source",
                "revision": 1,
                "kind": "doris",
                "config": {"host": "unused.invalid", "database": "synthetic"},
            }
        },
        "operations": {
            "amount": {
                "connection_ref": "source",
                "query": "SELECT :event_id AS event_id",
                "outputs": {"amount": "rows.0.amount"},
            }
        },
        "graph": {
            "nodes": [
                {
                    "id": "data",
                    "kind": "data",
                    "config": {"operation_ref": "amount"},
                    "bindings": {"event_id": "request.event_id"},
                },
                {"id": "output", "kind": "output", "bindings": {"amount": "nodes.data.amount"}},
            ]
        },
    }
    graph = current_numeric_source_fixture(graph)
    async with case.database.sessions() as session:
        source_candidate = await RuleService(session, case.settings).create(case.policy_id, CreateChangeCommand(bundle=graph), case.actor)
    source = await SimulationService(
        case.database, case.settings, PolicyRunner(ConnectorRegistry({"doris": collector}))
    ).evaluate(
        SimulationTarget(id=source_candidate.uid, policy_id=case.policy_id, bundle=graph),
        {"event_id": 1},
        case.actor, business_id="validation-business",
    )
    assert source["result"] == {"amount": 42} and collector.calls == 1
    attempts = 0

    def deny_fetch(self, kind):
        nonlocal attempts
        attempts += 1
        raise AssertionError("历史回放不允许解析或调用任何实时连接器")

    monkeypatch.setattr(ConnectorRegistry, "get", deny_fetch)
    arguments = {**case.arguments, "run_id": source["run_id"]}
    gateway = case.gateway()
    replay = await gateway.run("history.replay", arguments, "snapshot", case.claim, case.config)
    assert replay["status"] == "SUCCEEDED" and replay["result"] == {"amount": 42}
    assert replay["coverage"]["covered_data_nodes"] == 1
    async with case.database.sessions() as session:
        snapshots = (
            await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == select(Run.id).where(Run.uid == replay["run_id"]).scalar_subquery()))
        ).all()
        assert len(snapshots) == 1 and snapshots[0].payload["value"] == {"amount": 42}
        changed_graph = {
            **graph,
            "operations": {"amount": {**graph["operations"]["amount"], "revision": 2}},
        }
        candidate = await RuleService(session, case.settings).create(
            case.policy_id, CreateChangeCommand(bundle=changed_graph), case.actor
        )
        candidate_id, candidate_digest = candidate.uid, candidate.content_digest
    missing = await gateway.run(
        "history.replay",
        {
            **arguments,
            "candidate_change_id": candidate_id,
            "expected_candidate_revision": 1,
            "expected_candidate_digest": candidate_digest,
        },
        "missing",
        case.claim,
        case.config,
    )
    assert missing["status"] == "FAILED" and missing["error"]["code"] == "SNAPSHOT_MISSING"
    assert missing["coverage"]["status"] == "INCOMPLETE" and missing["result"] is None
    successful_report = await gateway.run(
        "history.report",
        {**case.arguments, "replay_run_ids": [replay["run_id"]]},
        "snapshot-report",
        case.claim,
        case.config,
    )
    assert successful_report["statistics"]["comparison_mode"] == "ORIGINAL_RECHECK"
    assert successful_report["statistics"]["result_change"]["numerator"] == 0
    assert successful_report["statistics"]["baseline"]["quality"]["nodes"]["OK"]["numerator"] == 1
    failed_report = await gateway.run(
        "history.report",
        {**case.arguments, "replay_run_ids": [missing["run_id"]]},
        "missing-report",
        case.claim,
        case.config,
    )
    assert failed_report["statistics"]["result_change"]["denominator"] == 0
    assert failed_report["statistics"]["replay"]["failure_rate"]["numerator"] == 1
    assert attempts == 0 and collector.calls == 1


async def test_candidate_edit_during_acceptance_cannot_replace_selected_revision(
    history_gateway_case,
    monkeypatch,
):
    """在实际编译线程暂停，另一事务编辑候选，子回放仍只能接受原精确快照。"""
    from threading import Event

    from agent_platform.modules.policies.compiler import PolicyCompiler

    case = history_gateway_case
    original = PolicyCompiler.compile_snapshot
    entered, release = asyncio.Event(), Event()
    loop = asyncio.get_running_loop()
    paused = False

    def compile_with_barrier(self, raw, expected_digest=None):
        nonlocal paused
        if not paused:
            paused = True
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise AssertionError("候选并发测试未及时释放编译线程")
        return original(self, raw, expected_digest)

    monkeypatch.setattr(PolicyCompiler, "compile_snapshot", compile_with_barrier)
    gateway = case.gateway()
    running = asyncio.create_task(
        gateway.run(
            "history.replay", replay_arguments(case), "concurrent-edit", case.claim, case.config
        )
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        async with case.database.sessions() as session:
            changed = await RuleService(session, case.settings).save(
                case.candidate_id,
                SaveChangeCommand(expected_revision=1, bundle=bundle(88)),
                case.actor,
            )
            assert changed.revision == 2
    finally:
        release.set()
    result = await running
    assert result["candidate_revision"] == 1 and result["bundle_digest"] == case.candidate_digest
    assert result["result"] == {"score": 2}


async def test_human_replay_concurrent_same_key_keeps_original_idempotency(
    history_gateway_case,
    monkeypatch,
):
    """强制两个独立接受事务同时查不到幂等键，人工入口仍必须复用唯一运行。"""
    from sqlalchemy import func

    from agent_platform.modules.runs.replay import ReplayCommand, ReplayService

    case = history_gateway_case
    key = new_id()
    barrier = asyncio.Barrier(2)
    original = RunService.accept_generic

    async def accept_after_both_miss(service, session, command, actor):
        original_scalar = session.scalar
        first = True

        async def first_lookup(*args, **kwargs):
            nonlocal first
            result = await original_scalar(*args, **kwargs)
            if first:
                first = False
                assert result is None
                async with asyncio.timeout(5):
                    await barrier.wait()
            return result

        with monkeypatch.context() as scoped:
            scoped.setattr(session, "scalar", first_lookup)
            return await original(service, session, command, actor)

    monkeypatch.setattr(RunService, "accept_generic", accept_after_both_miss)
    command = ReplayCommand(source_run_id=case.source_id, idempotency_key=key)
    service = ReplayService(case.database, case.settings)
    results = await asyncio.gather(
        service.evaluate(command, case.actor),
        service.evaluate(command, case.actor),
        return_exceptions=True,
    )
    assert all(isinstance(result, dict) for result in results), results
    assert results[0]["run_id"] == results[1]["run_id"]
    async with case.database.sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(Run)
            .where(
                Run.tenant_id == case.actor.tenant_id,
                Run.kind == "REPLAY",
                Run.request_id == key,
            )
        )
        assert count == 1


async def test_history_accept_does_not_commit_child_after_parent_deadline(
    history_gateway_case,
    monkeypatch,
):
    """父fence取得后本地编译跨过真实截止时间，子运行和回执必须整笔回滚。"""
    from threading import Event

    from agent_platform.bootstrap.database import database_now
    from agent_platform.modules.policies.compiler import PolicyCompiler

    case = history_gateway_case
    async with case.database.sessions.begin() as session:
        row = await session.get(Run, case.claim.internal_id)
        row.deadline = await database_now(session) + timedelta(seconds=1)
    original = PolicyCompiler.compile_snapshot
    entered, release = asyncio.Event(), Event()
    loop = asyncio.get_running_loop()

    def wait_past_deadline(self, raw, expected_digest=None):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(5):
            raise AssertionError("截止时间测试未释放编译线程")
        return original(self, raw, expected_digest)

    monkeypatch.setattr(PolicyCompiler, "compile_snapshot", wait_past_deadline)
    running = asyncio.create_task(
        case.gateway().run(
            "history.replay", replay_arguments(case), "expired-accept", case.claim, case.config
        )
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await asyncio.sleep(1.1)
    finally:
        release.set()
    with pytest.raises(DomainError) as expired:
        await running
    assert expired.value.code == "STALE_ATTEMPT"
    async with case.database.sessions() as session:
        child = await session.scalar(
            select(Run).where(Run.tenant_id == case.actor.tenant_id, Run.kind == "REPLAY")
        )
        receipt = await session.scalar(
            select(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id)
        )
        assert child is None and receipt is None
