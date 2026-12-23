"""A11 本机 MySQL：原始复制/CAS、预算账本原子性、恢复累计和本人读取边界。"""

import asyncio
import os
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import usage_by_uid
from sqlalchemy import event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_agent_configuration import environment as environment

from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.config_diff import AgentDiffService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.management import AgentManagementService
from agent_platform.modules.agents.management_schemas import (
    AgentDiffQuery,
    AgentRunHistoryQuery,
    CopyAgentCommand,
    SetAgentEnabledCommand,
)
from agent_platform.modules.agents.models import (
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    ResumeAgentCommand,
    SendMessageCommand,
)
from agent_platform.modules.agents.usage import AgentUsageService
from agent_platform.modules.agents.usage_contracts import ReportedModelUsage
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage, ModelRequestOutcome
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run, RunAttempt
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def local_target_before_fixtures():
    url = make_url(Settings().database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


async def accepted(environment, *, context_token_budget: int | None = None):
    database, settings, actor = environment
    async with database.sessions() as session:
        asset = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="本地账本协议",
                base_url="https://never-contact.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="not-a-live-secret"),
            ),
            actor,
        )
        config = CreateAgentCommand(name="账本v4").config
        if context_token_budget is not None:
            config.memory.context_token_budget = context_token_budget
        config.model.connection_id = asset["id"]
        config.model.model_id = "fake"
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="本人运行", config=config), actor)
        await profiles.publish(profile["id"], 1, actor)
    service = ConversationService(database, settings)
    thread = await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    run = await service.send(
        thread["id"], SendMessageCommand(content="合成输入", idempotency_key=new_id()), actor
    )
    claim = await RunService(database, settings).claim(run["id"], kind="AGENT")
    budget = AgentBudget(database, claim, config)
    await budget.start()
    return profile, thread, claim, budget, config


@pytest.mark.parametrize("manifest", [None, {"model_revision": 7, "mcp_revisions": {"fixed": 2}}])
async def test_copy_exact_latest_raw_digest_and_isolated_history(environment, manifest):
    database, settings, actor = environment
    identifier = new_id()
    raw = AgentConfig().model_dump(mode="json")
    raw["prompt"]["system_prompt"] = "固定正文，不改历史字段"
    source_digest = digest(
        raw if manifest is None else {"config": raw, "dependency_bindings": manifest}
    )
    async with database.sessions.begin() as session:
        profile_row = AgentProfile(
                uid=identifier,
                tenant_id=actor.tenant_id,
                owner_id=actor.internal_id,
                name="旧资源",
                description="元数据",
                visibility="tenant",
                enabled=True,
                revision=2,
                active_revision=1,
            )
        session.add(profile_row)
        await session.flush()
        session.add_all(
            [
                AgentProfileRevision(
                    profile_id=profile_row.id,
                    revision=1,
                    config=raw,
                    schema_version=4,
                    dependency_bindings=manifest,
                    digest=source_digest,
                    published=True,
                    creator_id=actor.internal_id,
                ),
                AgentProfileRevision(
                    profile_id=profile_row.id,
                    revision=2,
                    config=deepcopy(raw),
                    schema_version=4,
                    digest=digest(raw),
                    creator_id=actor.internal_id,
                ),
            ]
        )
    async with database.sessions() as session:
        service = AgentManagementService(session, settings)
        command = CopyAgentCommand(
            source_revision=1, expected_source_digest=source_digest, name="明确旧版副本"
        )
        copied = await service.copy(identifier, command, actor)
        assert copied["config"] == raw and copied["schema_version"] == 4
        assert copied["dependency_bindings"] == manifest
        assert copied["owner_id"] == actor.id and copied["visibility"] == "private"
        assert (
            not copied["enabled"] and copied["active_revision"] is None and copied["revision"] == 1
        )
        fixed = await AgentProfileService(session, settings).version(copied["id"], 1, actor)
        assert not fixed["published"] and fixed["digest"] == source_digest
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AgentThread)
                .where(AgentThread.profile_id == select(AgentProfile.id).where(AgentProfile.uid == copied["id"]).scalar_subquery())
            )
            == 0
        )
        with pytest.raises(DomainError) as error:
            await service.copy(
                identifier, command.model_copy(update={"expected_source_digest": "0" * 64}), actor
            )
        assert error.value.code == "AGENT_SOURCE_DIGEST_CONFLICT"
        await session.rollback()
        foreign = actor.model_copy(update={"tenant_id": "different"})
        with pytest.raises(DomainError):
            await service.copy(identifier, command, foreign)


async def test_enabled_cas_noop_preserves_active_and_raw(environment):
    database, settings, actor = environment
    profile, _, _, _, _ = await accepted(environment)
    async with database.sessions() as session:
        original = deepcopy(
            await AgentProfileService(session, settings).version(profile["id"], 1, actor)
        )

    async def disable():
        async with database.sessions() as session:
            return await AgentManagementService(session, settings).set_enabled(
                profile["id"],
                SetAgentEnabledCommand(
                    expected_revision=1, enabled=False, reason="合成测试停用当前配置"
                ),
                actor,
            )

    results = await asyncio.gather(disable(), disable(), return_exceptions=True)
    assert (
        sum(
            isinstance(result, DomainError) and result.code == "REVISION_CONFLICT"
            for result in results
        )
        == 1
    )
    async with database.sessions() as session:
        service = AgentManagementService(session, settings)
        same = await service.set_enabled(
            profile["id"],
            SetAgentEnabledCommand(
                expected_revision=2, enabled=False, reason="重复状态不应产生版本"
            ),
            actor,
        )
        assert same["revision"] == 2 and same["active_revision"] == 1
        versions = AgentProfileService(session, settings)
        second = await versions.version(profile["id"], 2, actor)
        assert (
            second["config"] == original["config"]
            and second["dependency_bindings"] == original["dependency_bindings"]
        )
        assert second["digest"] == original["digest"] and not second["published"]
        diff = await AgentDiffService(session, settings).diff(
            profile["id"], AgentDiffQuery(from_revision=1, to_revision=2), actor
        )
        assert diff["changes"] == []
        same = await service.set_enabled(
            profile["id"],
            SetAgentEnabledCommand(
                expected_revision=2, enabled=True, reason="合成测试恢复配置启用"
            ),
            actor,
        )
        assert same["revision"] == 3 and same["active_revision"] == 1


async def test_usage_atomic_reserve_settle_rollback_and_idempotence(environment):
    database, _, _ = environment
    _, _, claim, budget, _ = await accepted(environment)

    def fail_new(session, context, instances):
        if any(isinstance(item, AgentModelRequestUsage) for item in session.new):
            raise RuntimeError("synthetic ledger write failure")

    event.listen(Session, "before_flush", fail_new)
    try:
        with pytest.raises(RuntimeError):
            await budget.reserve_model(100)
    finally:
        event.remove(Session, "before_flush", fail_new)
    async with database.sessions() as session:
        extension = await session.get(AgentRun, claim.internal_id)
        assert extension.model_calls == 0 and extension.tokens_reserved == 0
        assert await usage_by_uid(session, claim.run_id, 1) is None
    reservation = await budget.reserve_model(100)

    def fail_settle(session, context, instances):
        if any(isinstance(item, AgentModelRequestUsage) and item.settled for item in session.dirty):
            raise RuntimeError("synthetic settle failure")

    event.listen(Session, "before_flush", fail_settle)
    reported = ReportedModelUsage(total_tokens=8, input_tokens=5, output_tokens=3)
    try:
        with pytest.raises(RuntimeError):
            await budget.settle_model(reservation, 8, reported=reported)
    finally:
        event.remove(Session, "before_flush", fail_settle)
    async with database.sessions() as session:
        assert (await session.get(AgentRun, claim.internal_id)).tokens_reserved == reservation.tokens
        assert not (await usage_by_uid(session, claim.run_id, 1)).settled
    await asyncio.gather(
        budget.settle_model(reservation, 8, reported=reported),
        budget.settle_model(reservation, 8, reported=reported),
    )
    async with database.sessions() as session:
        assert (await session.get(AgentRun, claim.internal_id)).tokens_reserved == 8
    with pytest.raises(DomainError) as error:
        await budget.settle_model(reservation, 9)
    assert error.value.code == "AGENT_USAGE_CONFLICT"


async def test_usage_resume_accumulates_unknown_and_owner_visibility(environment):
    database, settings, actor = environment
    profile, _, claim, budget, config = await accepted(environment)
    first = await budget.reserve_model(20)
    await budget.settle_model(first, None)
    await budget.finish(0.2)
    runs = RunService(database, settings)
    await runs.pause(claim, {"interrupt_bindings": {}})
    async with database.sessions() as session:
        incomplete = await AgentUsageService(session).read(claim.run_id, actor)
        assert incomplete.human_wait_status == "unknown" and incomplete.human_wait_seconds is None
    await ConversationService(database, settings).resume(
        claim.run_id, ResumeAgentCommand(decision="reject"), actor
    )
    resumed = await runs.claim(claim.run_id, kind="AGENT")
    assert resumed.attempt > claim.attempt
    next_budget = AgentBudget(database, resumed, config)
    await next_budget.start()
    second = await next_budget.reserve_model(30)
    assert second.call_index == 2
    await next_budget.settle_model(
        second, 0, reported=ReportedModelUsage(total_tokens=0, input_tokens=0, output_tokens=0)
    )
    # 旧attempt的迟到失败观察不能覆盖新attempt记录。
    await budget.finish_model(second, ModelRequestOutcome.FAILED)
    async with database.sessions() as session:
        usage = await AgentUsageService(session).read(claim.run_id, actor)
        assert usage.coverage == "complete" and usage.reported_attempts == 1
        assert usage.reported_total_tokens == 0 and usage.unknown_usage_attempts == 1
        assert (
            usage.budget_tokens == first.tokens
            and usage.active_seconds_recorded == pytest.approx(0.2)
        )
        assert usage.human_wait_seconds >= 0 and usage.human_wait_status == "recorded"
        assert len(usage.human_wait_intervals) == 1
        assert (
            usage.attempts[0].outcome == ModelRequestOutcome.SUCCEEDED
            and not usage.attempts[0].settled
        )
        page = await AgentUsageService(session).history(
            profile["id"], AgentRunHistoryQuery(profile_revision=1), actor
        )
        assert page.total == 1 and page.items[0].run_id == claim.run_id
        assert (
            await AgentUsageService(session).history(
                profile["id"], AgentRunHistoryQuery(offset=1), actor
            )
        ).items == []
        readonly = actor.model_copy(update={"permissions": frozenset({Permission.READ})})
        assert (
            await AgentUsageService(session).read(claim.run_id, readonly)
        ).run_id == claim.run_id
        other = actor.model_copy(update={"id": new_id(), "internal_id": -1})
        assert (
            await AgentUsageService(session).history(profile["id"], AgentRunHistoryQuery(), other)
        ).total == 0
        with pytest.raises(DomainError):
            await AgentUsageService(session).read(claim.run_id, other)
        await session.rollback()
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentProfile).where(AgentProfile.uid == profile["id"]))
        row.visibility = "private"
        row.owner_id = (await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id, username=new_id()))).internal_id
    async with database.sessions() as session:
        with pytest.raises(DomainError):
            await AgentUsageService(session).read(claim.run_id, actor)


async def test_usage_no_rows_is_unknown_legacy_not_instrumented(environment):
    database, _, actor = environment
    profile, _, claim, _, _ = await accepted(environment)
    async with database.sessions.begin() as session:
        run = await session.get(Run, claim.internal_id)
        old = deepcopy(run.bundle)
        old["config"] = {"schema_version": 1}
        run.bundle = old
        extension = await session.get(AgentRun, claim.internal_id)
        extension.model_calls = 3
        extension.tokens_reserved = 1234
    async with database.sessions() as session:
        result = await AgentUsageService(session).read(claim.run_id, actor)
        assert result.instrumentation == "not_instrumented" and result.coverage == "unknown"
        assert result.reported_total_tokens is None and result.unknown_usage_attempts == 3
        assert result.budget_tokens == 1234 and result.attempts == []


async def test_profile_run_history_long_page_batches_usage_and_filters_owner(environment):
    database, settings, actor = environment
    profile, thread, claim, _, _ = await accepted(environment)
    from datetime import timedelta

    from agent_platform.bootstrap.database import utcnow

    async with database.sessions.begin() as session:
        original = await session.get(Run, claim.internal_id)
        claim_thread_id = await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread["id"]))
        for index in range(105):
            identifier = new_id()
            created = utcnow() + timedelta(microseconds=index)
            run_row = Run(
                    uid=identifier,
                    tenant_id=actor.tenant_id,
                    client_id=original.client_id,
                    actor_id=actor.internal_id,
                    kind="AGENT",
                    mode="BACKGROUND",
                    scenario="history.page",
                    request_id=identifier,
                    input_digest=original.input_digest,
                    bundle_digest=original.bundle_digest,
                    bundle=deepcopy(original.bundle),
                    inputs={},
                    permissions=list(actor.permissions),
                    status="SUCCEEDED",
                    deadline=original.deadline,
                    as_of_time=created,
                    next_attempt_at=created,
                    created_at=created,
                    completed_at=created,
                )
            session.add(run_row)
            await session.flush()
            session.add(
                AgentRun(
                    run_id=run_row.id,
                    thread_id=claim_thread_id,
                    request_key=identifier,
                    input_digest=original.input_digest,
                    profile_revision=1,
                )
            )
    queries = []

    def observe(connection, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(1)

    event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with database.sessions() as session:
            page = await AgentUsageService(session).history(
                profile["id"], AgentRunHistoryQuery(offset=100, limit=10), actor
            )
            assert page.total == 106 and len(page.items) == 6
            assert page.items[-1].run_id == claim.run_id
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", observe)
    assert len(queries) <= 6
    async with database.sessions() as session:
        filtered = await AgentUsageService(session).history(
            profile["id"], AgentRunHistoryQuery(status="SUCCEEDED"), actor
        )
        assert filtered.total == 105
        other = actor.model_copy(update={"id": new_id(), "internal_id": -1})
        assert (
            await AgentUsageService(session).history(profile["id"], AgentRunHistoryQuery(), other)
        ).total == 0


@pytest.mark.parametrize("view", ["history", "detail"])
async def test_usage_queries_do_not_load_tool_catalog_or_resume_payload(environment, view):
    """用量读取按列投影，避免每个摘要载入大工具目录或人工恢复正文。"""
    database, _, actor = environment
    profile, _, claim, _, _ = await accepted(environment)
    async with database.sessions.begin() as session:
        extension = await session.get(AgentRun, claim.internal_id)
        extension.tool_catalog = {"large": "synthetic-directory" * 10000}
        extension.resume_payload = {"large": "synthetic-resume" * 10000}
    statements = []

    def observe(connection, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with database.sessions() as session:
            service = AgentUsageService(session)
            if view == "history":
                result = await service.history(profile["id"], AgentRunHistoryQuery(), actor)
                assert result.total == 1
            else:
                result = await service.read(claim.run_id, actor)
                assert result.run_id == claim.run_id
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", observe)
    assert statements
    for column in (
        "agent_run.tool_catalog",
        "agent_run.resume_payload",
        "run_attempt.token",
        "run_attempt.environment",
        "run_attempt.failure_evidence",
    ):
        assert not any(column in statement for statement in statements), column


async def test_http_management_usage_requires_live_identity_and_keeps_unknown(environment):
    import httpx

    from agent_platform.api.app import create_app
    from agent_platform.modules.identity.models import Identity
    from agent_platform.modules.identity.service import IdentityService

    database, settings, actor = environment
    settings = settings.model_copy(update={"bootstrap_tenant_id": actor.tenant_id})
    issuer = await persisted_actor(
        database,
        ActorFixtureOptions(tenant_id=actor.tenant_id, username="usage-issuer", is_admin=True),
    )
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="usage-service",
            kind="service",
            permissions=actor.permissions - {Permission.REVIEW},
        ),
    )
    profile, _, claim, budget, _ = await accepted((database, settings, actor))
    reservation = await budget.reserve_model(5)
    await budget.finish_model(reservation, ModelRequestOutcome.FAILED)
    async with database.sessions() as session:
        key = await IdentityService(session, settings).issue_key(actor.id, issuer)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://local",
            headers={"Authorization": "Bearer " + key["api_key"]},
        ) as client,
    ):
        response = await client.get(f"/admin/riskcenter/agent-runs/{claim.run_id}/usage")
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["reported_total_tokens"] is None and result["coverage"] == "complete"
        assert result["attempts"][0]["outcome"] == "FAILED" and result["human_wait_intervals"] == []
        assert (await client.get(f"/admin/riskcenter/agents/{profile['id']}/runs?limit=1")).json()["total"] == 1
        version = (await client.get(f"/admin/riskcenter/agents/{profile['id']}/versions/1")).json()
        copied = await client.post(
            f"/admin/riskcenter/agents/{profile['id']}/copies",
            json={
                "source_revision": 1,
                "expected_source_digest": version["digest"],
                "name": "HTTP精确副本",
            },
        )
        assert copied.status_code == 201 and not copied.json()["enabled"]
        enabled = await client.post(
            f"/admin/riskcenter/agents/{profile['id']}/enabled",
            json={"expected_revision": 1, "enabled": False, "reason": "本机HTTP合成停用验证"},
        )
        assert enabled.status_code == 200 and enabled.json()["active_revision"] == 1
        diff = await client.get(f"/admin/riskcenter/agents/{profile['id']}/diff?from_revision=1&to_revision=2")
        assert diff.status_code == 200 and diff.json()["changes"] == []
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, actor.internal_id)
            identity.permissions = [Permission.READ]
        denied = await client.post(
            f"/admin/riskcenter/agents/{profile['id']}/enabled",
            json={"expected_revision": 2, "enabled": True, "reason": "撤权不得改变资源状态"},
        )
        assert denied.status_code == 403
        assert (await client.get(f"/admin/riskcenter/agent-runs/{claim.run_id}/usage")).status_code == 200
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, actor.internal_id)
            identity.enabled = False
        assert (await client.get(f"/admin/riskcenter/agent-runs/{claim.run_id}/usage")).status_code in {401, 403}


async def test_terminal_cancellation_observation_and_partial_historical_coverage(environment):
    database, settings, actor = environment
    _, _, claim, budget, _ = await accepted(environment)
    async with database.sessions.begin() as session:
        extension = await session.get(AgentRun, claim.internal_id)
        # 模拟上线前已存在的物理预留，不为旧次数伪造账本。
        extension.model_calls = 2
        extension.tokens_reserved = 1234
    reservation = await budget.reserve_model(20)
    assert reservation.call_index == 3
    await RunService(database, settings).cancel(claim.run_id, actor)
    await budget.finish_model(reservation, ModelRequestOutcome.CANCELLED)
    async with database.sessions() as session:
        row = await usage_by_uid(session, claim.run_id, 3)
        assert row.outcome == ModelRequestOutcome.CANCELLED and row.reported_total_tokens is None
        usage = await AgentUsageService(session).read(claim.run_id, actor)
        assert usage.coverage == "partial" and usage.recorded_attempts == 1
        assert usage.unknown_usage_attempts == 3 and usage.reported_total_tokens is None
        assert usage.budget_tokens == 1234 + reservation.tokens
        assert usage.wall_complete


@pytest.mark.parametrize(
    "damage", ["missing", "duplicate", "reversed", "overlap", "unknown_attempt", "missing_attempt"]
)
async def test_human_wait_requires_every_unique_complete_pair(environment, damage):
    """两次真实暂停/恢复中的任一证据损坏，都不能把剩余部分宣称完整等待。"""
    database, settings, actor = environment
    _, _, claim, _, _ = await accepted(environment)
    runs = RunService(database, settings)
    conversations = ConversationService(database, settings)
    current = claim
    for _ in range(2):
        await runs.pause(current, {"interrupt_bindings": {}})
        await conversations.resume(current.run_id, ResumeAgentCommand(decision="reject"), actor)
        current = await runs.claim(current.run_id, kind="AGENT")
        assert current is not None
    async with database.sessions() as session:
        complete = await AgentUsageService(session).read(claim.run_id, actor)
        assert complete.human_wait_status == "recorded" and len(complete.human_wait_intervals) == 2
    async with database.sessions.begin() as session:
        rows = list(
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.resource_id == claim.run_id,
                    AuditRecord.action.in_(["run.pause", "run.resume"]),
                )
            )
        )
        pairs = {(row.payload["attempt"], row.action): row for row in rows}
        pause, resume = pairs[(2, "run.pause")], pairs[(2, "run.resume")]
        if damage == "missing":
            await session.delete(resume)
        elif damage == "duplicate":
            session.add(
                AuditRecord(
                    tenant_id=actor.tenant_id,
                    actor_id=actor.internal_id,
                    action=resume.action,
                    resource_id=claim.run_id,
                    payload=deepcopy(resume.payload),
                    created_at=resume.created_at,
                )
            )
        elif damage == "reversed":
            resume.created_at = pause.created_at - timedelta(seconds=1)
        elif damage == "overlap":
            pause.created_at = pairs[(1, "run.pause")].created_at
        elif damage == "unknown_attempt":
            resume.payload = {"attempt": 99}
        else:
            attempt = await session.scalar(
                select(RunAttempt).where(RunAttempt.run_id == claim.internal_id, RunAttempt.attempt == 1)
            )
            await session.delete(attempt)
    async with database.sessions() as session:
        partial = await AgentUsageService(session).read(claim.run_id, actor)
        assert partial.human_wait_status == "unknown"
        assert partial.human_wait_seconds is None and partial.human_wait_intervals == []


@pytest.mark.parametrize("terminal", [False, True])
async def test_usage_observation_requires_persistent_attempt_token_and_tenant(
    environment, terminal
):
    """终态清除活动token不等于失去归属校验；伪token和跨租户均不能写账本。"""
    database, settings, actor = environment
    _, _, claim, budget, config = await accepted(environment)
    reservation = await budget.reserve_model(20)
    if terminal:
        await RunService(database, settings).cancel(claim.run_id, actor)
    for context in (
        replace(claim.context, attempt_token="forged-token"),
        replace(claim.context, tenant_id="foreign-tenant"),
    ):
        forged = AgentBudget(database, replace(claim, context=context), config)
        await forged.finish_model(reservation, ModelRequestOutcome.FAILED)
    async with database.sessions() as session:
        row = await usage_by_uid(session, claim.run_id, reservation.call_index)
        assert row.outcome == ModelRequestOutcome.RESERVED and row.finished_at is None
    await budget.finish_model(
        reservation, ModelRequestOutcome.CANCELLED if terminal else ModelRequestOutcome.FAILED
    )
    async with database.sessions() as session:
        row = await usage_by_uid(session, claim.run_id, reservation.call_index)
        assert row.finished_at is not None and not row.settled
        assert (await session.get(AgentRun, claim.internal_id)).tokens_reserved == reservation.tokens
