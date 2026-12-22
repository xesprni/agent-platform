"""真实MySQL/ASGI验证完整用量聚合、有界明细分页、未知语义及本人范围；无模型网络。"""

import os
from copy import deepcopy
from dataclasses import dataclass, replace

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import human_access_token
from sqlalchemy import event, inspect
from sqlalchemy.engine import make_url
from test_agent_management_usage import accepted
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.management_schemas import AgentRunHistoryQuery, AgentUsageQuery
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.schemas import CreateThreadCommand, SendMessageCommand
from agent_platform.modules.agents.usage import AgentUsageService
from agent_platform.modules.agents.usage_contracts import AgentRunHistoryPage
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage, ModelRequestOutcome
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@dataclass(frozen=True, kw_only=True)
class UsageCase:
    """独占租户的正式Profile/会话/Run关联，只在其账本构造合成观测。"""

    database: Database
    settings: Settings
    actor: Actor
    profile_id: str
    claim: RunClaim


@pytest.fixture(autouse=True, scope="module")
def explicit_qa_database() -> None:
    """禁止未导出QA配置时回退读日常.env并写入历史夹具。"""
    if os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT") != "25416":
        pytest.skip("需要显式隔离QA环境25416")
    url = make_url(Settings(_env_file=None).database_url)
    assert url.host == "127.0.0.1" and url.port == 25416


@pytest.fixture
async def usage_case(core: tuple[Database, Settings, Actor]) -> UsageCase:
    database, settings, actor = core
    profile, _, claim, _, _ = await accepted(core)
    assert claim is not None
    return UsageCase(database=database, settings=settings, actor=actor,
                     profile_id=str(profile["id"]), claim=claim)


async def seed_ledger(case: UsageCase, variant: str = "complete") -> list[int]:
    """一次ORM事务写103槽合成观测，覆盖缺号/部分报告；不伪称真实供应商调用。"""
    indices = list(range(2, 105)) if variant == "shifted" else list(range(1, 104))
    if variant == "gap":
        indices.remove(102)
    now = utcnow()
    rows = []
    total: int | None
    input_tokens: int | None
    output_tokens: int | None
    for index in indices:
        total, input_tokens, output_tokens = (0, 0, 0) if index == 103 else (10, 6, 4)
        if variant == "partial" and index == 101:
            input_tokens = None
        if variant == "partial" and index == 102:
            total, input_tokens, output_tokens = None, 777, 888
        if variant == "partial" and index == 103:
            output_tokens = None
        if variant == "no_report":
            total = None
        rows.append(AgentModelRequestUsage(
            run_id=case.claim.internal_id, call_index=index, reserved_tokens=20,
            reported_total_tokens=total, reported_input_tokens=input_tokens,
            reported_output_tokens=output_tokens, settled=total is not None,
            outcome=ModelRequestOutcome.SUCCEEDED, started_at=now, finished_at=now,
        ))
    async with case.database.sessions.begin() as session:
        extension = await session.get(AgentRun, case.claim.internal_id)
        assert extension is not None
        extension.model_calls = 103
        extension.tokens_reserved = 2060
        session.add_all(rows)
    return indices


@pytest.mark.parametrize("variant,expected", [
    ("complete", {"coverage": "complete", "recorded_attempts": 103, "reported_attempts": 103,
                  "unknown_usage_attempts": 0, "reported_total_tokens": 1020,
                  "reported_input_tokens": 612, "reported_output_tokens": 408}),
    ("gap", {"coverage": "partial", "recorded_attempts": 102, "reported_attempts": 102,
             "unknown_usage_attempts": 1, "reported_total_tokens": 1010,
             "reported_input_tokens": 606, "reported_output_tokens": 404}),
    ("partial", {"coverage": "complete", "recorded_attempts": 103, "reported_attempts": 102,
                 "unknown_usage_attempts": 1, "reported_total_tokens": 1010,
                 "reported_input_tokens": None, "reported_output_tokens": None}),
    ("no_report", {"coverage": "complete", "recorded_attempts": 103, "reported_attempts": 0,
                   "unknown_usage_attempts": 103, "reported_total_tokens": None,
                   "reported_input_tokens": None, "reported_output_tokens": None}),
    ("shifted", {"coverage": "partial", "recorded_attempts": 103, "reported_attempts": 103,
                 "unknown_usage_attempts": 0, "reported_total_tokens": 1020,
                 "reported_input_tokens": 612, "reported_output_tokens": 408}),
])
async def test_full_summary_is_independent_of_attempt_page(
    usage_case: UsageCase, variant: str, expected: dict[str, int | str | None]
) -> None:
    case = usage_case
    indices = await seed_ledger(case, variant)
    async with case.database.sessions() as session:
        service = AgentUsageService(session)
        first = await service.read(case.claim.run_id, case.actor)
        tail = await service.read(case.claim.run_id, case.actor, query=AgentUsageQuery(offset=100, limit=10))
        empty = await service.read(case.claim.run_id, case.actor, query=AgentUsageQuery(offset=1000, limit=10))
        history = await service.history(case.profile_id, AgentRunHistoryQuery(), case.actor)
    assert len(first.attempts) == 100 and first.attempts_limit == 100
    assert [row.call_index for row in first.attempts] == indices[:100]
    assert [row.call_index for row in tail.attempts] == indices[100:]
    assert tail.attempts_offset == 100 and tail.attempts_limit == 10
    assert empty.attempts == [] and empty.attempts_offset == 1000
    assert history.total == 1
    for view in (first, tail, empty, history.items[0].usage):
        values = view.model_dump()
        for key, value in expected.items():
            assert values[key] == value
    assert first.attempts_total == tail.attempts_total == empty.attempts_total == len(indices)


async def test_history_batches_aggregates_without_loading_attempts_or_bodies(usage_case: UsageCase) -> None:
    case = usage_case
    await seed_ledger(case)
    conversations = ConversationService(case.database, case.settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=case.profile_id), case.actor)
    accepted_run = await conversations.send(
        str(thread["id"]), SendMessageCommand(content="第二个合成运行", idempotency_key=new_id()), case.actor
    )
    claim = await RunService(case.database, case.settings).claim(str(accepted_run["id"]), kind="AGENT")
    assert claim is not None
    await seed_ledger(replace(case, claim=claim))

    async def history_probe(limit: int) -> tuple[AgentRunHistoryPage, list[str], int]:
        statements: list[str] = []
        attempt_objects = 0

        def observed(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement.lower())

        def loaded(session, instance):
            nonlocal attempt_objects
            if isinstance(instance, Run):
                assert {"inputs", "result", "bundle"}.issubset(inspect(instance).unloaded)
            if isinstance(instance, AgentRun):
                assert {"tool_catalog", "resume_payload"}.issubset(inspect(instance).unloaded)
            if isinstance(instance, AgentModelRequestUsage):
                attempt_objects += 1

        event.listen(case.database.engine.sync_engine, "before_cursor_execute", observed)
        try:
            async with case.database.sessions() as session:
                event.listen(session.sync_session, "loaded_as_persistent", loaded)
                page = await AgentUsageService(session).history(
                    case.profile_id, AgentRunHistoryQuery(limit=limit), case.actor
                )
        finally:
            event.remove(case.database.engine.sync_engine, "before_cursor_execute", observed)
        return page, statements, attempt_objects

    single, single_queries, single_objects = await history_probe(1)
    multiple, multiple_queries, multiple_objects = await history_probe(100)
    assert single.total == multiple.total == 2 and len(multiple.items) == 2
    assert len(single_queries) == len(multiple_queries) <= 6
    assert single_objects == multiple_objects == 0
    aggregates = [sql for sql in multiple_queries if "agent_model_request_usage" in sql]
    assert len(aggregates) == 1 and "group by" in aggregates[0]
    assert all(item.usage.recorded_attempts == 103 for item in multiple.items)
    assert all(item.usage.reported_total_tokens == 1020 for item in multiple.items)


async def test_http_pagination_and_owner_tenant_boundaries(usage_case: UsageCase) -> None:
    case = usage_case
    await seed_ledger(case)
    peer = await persisted_actor(case.database, ActorFixtureOptions(tenant_id=case.actor.tenant_id, username="peer"))
    foreign = await persisted_actor(case.database, ActorFixtureOptions(tenant_id=new_id(), username="foreign"))
    async with case.database.sessions() as session:
        for other in (peer, foreign):
            with pytest.raises(DomainError) as hidden:
                await AgentUsageService(session).read(case.claim.run_id, other)
            assert hidden.value.status_code == 404
        assert (await AgentUsageService(session).history(case.profile_id, AgentRunHistoryQuery(), peer)).total == 0
        with pytest.raises(DomainError) as hidden:
            await AgentUsageService(session).history(case.profile_id, AgentRunHistoryQuery(), foreign)
        assert hidden.value.status_code == 404
    token = await human_access_token(case.database, case.settings, case.actor)
    peer_token = await human_access_token(case.database, case.settings, peer)
    app = create_app(case.settings)
    app.state.database = case.database
    url = f"/admin/riskcenter/agent-runs/{case.claim.run_id}/usage"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver",
                                headers={"Authorization": f"Bearer {token}"}) as client:
        first = await client.get(url)
        second = await client.get(url, params={"offset": 100, "limit": 2})
        last = await client.get(url, params={"offset": 102, "limit": 2})
        assert first.status_code == second.status_code == last.status_code == 200
        assert len(first.json()["attempts"]) == 100
        assert second.json()["attempts_total"] == last.json()["attempts_total"] == 103
        assert second.json()["attempts_offset"] == 100 and second.json()["attempts_limit"] == 2
        assert [row["call_index"] for row in second.json()["attempts"]] == [101, 102]
        assert last.json()["attempts"][0]["reported_total_tokens"] == 0
        assert first.json()["reported_total_tokens"] == second.json()["reported_total_tokens"] == 1020
        for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
            assert (await client.get(url, params=params)).status_code == 422
        client.headers["Authorization"] = f"Bearer {peer_token}"
        assert (await client.get(url)).status_code == 404


async def test_legacy_missing_limits_are_not_rebuilt_from_creation_defaults(usage_case: UsageCase) -> None:
    case = usage_case
    async with case.database.sessions.begin() as session:
        row = await session.get(Run, case.claim.internal_id)
        assert row is not None
        historical = deepcopy(row.bundle)
        historical["config"] = {"schema_version": 1}
        # 仅构造本例历史缺字段快照，读取服务不得补新建预算或改写该JSON。
        row.bundle, row.bundle_digest = historical, digest(historical)
    async with case.database.sessions() as session:
        usage = await AgentUsageService(session).read(case.claim.run_id, case.actor)
        assert usage.fixed_limits == {} and usage.instrumentation == "not_instrumented"
        assert usage.coverage == "unknown" and usage.attempts_total == 0
        assert usage.reported_total_tokens is None and usage.attempts == []
        row = await session.get(Run, case.claim.internal_id)
        assert row is not None and row.bundle == historical
