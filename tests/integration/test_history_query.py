"""真实本机 MySQL 历史查询；随机租户合成记录，不读取已有业务数据。"""

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import delete, event, inspect, select
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.history.contracts import (
    HistoryAccessScope,
    HistoryLimits,
    HistoryListQuery,
    HistoryTraceQuery,
    HistoryWindow,
)
from agent_platform.modules.history.query import HistoryQueryService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass(frozen=True, kw_only=True)
class HistoryCase:
    """隔离数据集及精确清理标识；样本 A/B 同一时间，用 ID 消除翻页歧义。"""

    database: Database
    actor: Actor
    policy_id: str
    window: HistoryWindow
    scope: HistoryAccessScope
    samples: tuple[str, ...]
    excluded: tuple[str, ...]
    simulation_id: str


@pytest.fixture
async def history_case():
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy"
    assert url.host in {"127.0.0.1", "::1"} and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306")) and not url.query
    database = Database(settings)
    tenant_id, other_tenant, policy_id = new_id(), new_id(), new_id()
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id=tenant_id, username="history-test", permissions=frozenset({Permission.READ, Permission.DATA_READ})))
    start = datetime(2026, 1, 1)
    window = HistoryWindow(
        start=start.replace(tzinfo=UTC), end=(start + timedelta(days=1)).replace(tzinfo=UTC)
    )
    identifiers: list[str] = []
    foreign_policy_uid = new_id()
    async with database.sessions.begin() as session:
        policy = Policy(uid=policy_id, tenant_id=tenant_id, name="历史测试", scenario=new_id())
        foreign_policy = Policy(uid=foreign_policy_uid, tenant_id=tenant_id, name="其他策略", scenario=new_id())
        session.add_all([policy, foreign_policy])
        await session.flush()
        policy_ids = {policy_id: policy.id, foreign_policy_uid: foreign_policy.id}

    def sample(
        *,
        offset: timedelta = timedelta(),
        tenant: str = tenant_id,
        policy: str = policy_id,
        kind: str = "RULE",
        trace=None,
        error=None,
    ) -> Run:
        identifier = new_id()
        identifiers.append(identifier)
        return Run(
            uid=identifier,
            tenant_id=tenant,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            kind=kind,
            mode="ONLINE",
            scenario="isolated-history-query",
            request_id=new_id(),
            input_digest="0" * 64,
            policy_id=policy_ids[policy],
            policy_version=2,
            bundle_digest="1" * 64,
            bundle={"sensitive": "not selected"},
            inputs={},
            permissions=[],
            status=RunStatus.SUCCEEDED,
            deadline=start + timedelta(days=2),
            as_of_time=start,
            next_attempt_at=start,
            created_at=start + offset,
            completed_at=start + offset + timedelta(seconds=1),
            result={"decision": "review"},
            trace=trace,
            error=error,
        )

    a = sample(trace=[{"node_id": "data", "status": "MISSING"}], error={"trace_truncated": True})
    b = sample()
    c = sample(offset=timedelta(hours=1), trace=[])
    excluded = [
        sample(offset=timedelta(days=1)),
        sample(offset=timedelta(microseconds=-1)),
        sample(tenant=other_tenant),
        sample(policy=foreign_policy_uid),
        sample(kind="AGENT"),
    ]
    simulation = sample(kind="SIMULATION")
    try:
        async with database.sessions.begin() as session:
            session.add_all([a, b, c, *excluded, simulation])
        yield HistoryCase(
            database=database,
            actor=actor,
            policy_id=policy_id,
            window=window,
            scope=HistoryAccessScope(policy_ids=frozenset({policy_id})),
            samples=(a.uid, b.uid, c.uid),
            excluded=tuple(item.uid for item in excluded),
            simulation_id=simulation.uid,
        )
    finally:
        async with database.sessions.begin() as session:
            await session.execute(
                delete(Run).where(
                    Run.uid.in_(identifiers), Run.tenant_id.in_((tenant_id, other_tenant))
                )
            )
        await database.close()


async def test_history_stable_pagination_and_light_projection(history_case: HistoryCase) -> None:
    case = history_case
    async with case.database.sessions() as session:
        service = HistoryQueryService(session)
        query = HistoryListQuery(policy_id=case.policy_id, window=case.window, limit=2)
        first = await service.list(query, case.actor, case.scope)
        assert [item.run_id for item in first.items] == list(case.samples[:2])
        assert first.has_more and first.next_cursor
        assert all("inputs" not in item.model_dump() for item in first.items)
        second = await service.list(
            query.model_copy(update={"cursor": first.next_cursor}), case.actor, case.scope
        )
        assert [item.run_id for item in second.items] == [case.samples[2]]
        assert not second.has_more and second.next_cursor is None
        assert second.items[0].created_at.tzinfo is UTC
        changed = query.model_copy(update={"kind": "SIMULATION", "cursor": first.next_cursor})
        with pytest.raises(DomainError, match="游标"):
            await service.list(changed, case.actor, case.scope)
        simulations = await service.list(
            query.model_copy(update={"kind": "SIMULATION"}), case.actor, case.scope
        )
        assert [item.run_id for item in simulations.items] == [case.simulation_id]


async def test_history_list_loads_only_summary_columns_in_one_query(
    history_case: HistoryCase,
) -> None:
    """检查真实 ORM 加载列，防止仅 DTO 隐藏字段却仍从数据库拉大 JSON。"""
    case = history_case
    unloaded_columns: list[set[str]] = []
    statements = 0

    def loaded(session, row):
        unloaded_columns.append(set(inspect(row).unloaded))

    def executed(state):
        nonlocal statements
        statements += 1

    async with case.database.sessions() as session:
        event.listen(session.sync_session, "loaded_as_persistent", loaded)
        event.listen(session.sync_session, "do_orm_execute", executed)
        try:
            page = await HistoryQueryService(session).list(
                HistoryListQuery(policy_id=case.policy_id, window=case.window, limit=2),
                case.actor,
                case.scope,
            )
        finally:
            event.remove(session.sync_session, "loaded_as_persistent", loaded)
            event.remove(session.sync_session, "do_orm_execute", executed)
    assert len(page.items) == 2 and page.has_more
    assert statements == 1 and len(unloaded_columns) == 3
    assert all(
        {"bundle", "inputs", "result", "trace", "error", "permissions"} <= columns
        for columns in unloaded_columns
    )


async def test_history_trace_scope_and_unknown_evidence(history_case: HistoryCase) -> None:
    case = history_case
    async with case.database.sessions() as session:
        service = HistoryQueryService(session)
        query = HistoryTraceQuery(
            policy_id=case.policy_id, window=case.window, run_id=case.samples[0]
        )
        result = await service.trace(query, case.actor, case.scope)
        assert result.trace_available and result.trace_truncated
        assert result.trace == [{"node_id": "data", "status": "MISSING"}]
        missing = await service.trace(
            query.model_copy(update={"run_id": case.samples[1]}), case.actor, case.scope
        )
        assert not missing.trace_available and missing.trace is None
        empty = await service.trace(
            query.model_copy(update={"run_id": case.samples[2]}), case.actor, case.scope
        )
        assert empty.trace_available and empty.trace == []
        for excluded in (*case.excluded, case.simulation_id):
            with pytest.raises(DomainError) as caught:
                await service.trace(
                    query.model_copy(update={"run_id": excluded}), case.actor, case.scope
                )
            assert caught.value.code == "HISTORY_SAMPLE_NOT_FOUND"


async def test_history_rechecks_permissions_and_scope(history_case: HistoryCase) -> None:
    case = history_case
    query = HistoryListQuery(policy_id=case.policy_id, window=case.window)
    narrow = HistoryWindow(start=case.window.start + timedelta(hours=1), end=case.window.end)
    async with case.database.sessions() as session:
        service = HistoryQueryService(session)
        for permissions in (
            frozenset(),
            frozenset({Permission.READ}),
            frozenset({Permission.DATA_READ}),
        ):
            with pytest.raises(DomainError) as caught:
                await service.list(
                    query, case.actor.model_copy(update={"permissions": permissions}), case.scope
                )
            assert caught.value.code == "FORBIDDEN"
        for scope in (
            HistoryAccessScope(policy_ids=frozenset()),
            HistoryAccessScope(policy_ids=case.scope.policy_ids, window=narrow),
        ):
            with pytest.raises(DomainError) as caught:
                await service.list(query, case.actor, scope)
            assert caught.value.code == "HISTORY_SCOPE_DENIED"
        other = await service.list(
            query, case.actor.model_copy(update={"tenant_id": new_id()}), case.scope
        )
        assert other.items == []
        with pytest.raises(DomainError) as caught:
            await service.list(query.model_copy(update={"cursor": "%%%"}), case.actor, case.scope)
        assert caught.value.code == "HISTORY_CURSOR_INVALID"


async def test_history_rejects_oversized_trace_without_partial_success(
    history_case: HistoryCase,
) -> None:
    case = history_case
    async with case.database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == case.samples[0]))
        assert row is not None
        row.trace = [{"output": "x" * HistoryLimits.MAX_TRACE_BYTES}]
    async with case.database.sessions() as session:
        with pytest.raises(DomainError) as caught:
            await HistoryQueryService(session).trace(
                HistoryTraceQuery(
                    policy_id=case.policy_id, window=case.window, run_id=case.samples[0]
                ),
                case.actor,
                case.scope,
            )
        assert caught.value.code == "PAYLOAD_TOO_LARGE"


async def test_private_agent_simulation_is_not_shared_with_other_tenant_member(
    history_case: HistoryCase,
) -> None:
    """同租户不代表能读取另一人的 Agent 派生模拟；列表与单样本取证一致。"""
    case = history_case
    async with case.database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == case.simulation_id))
        assert row is not None
        row.mode = "AGENT_SIMULATION"
    other_actor = case.actor.model_copy(update={"id": new_id(), "internal_id": -1})
    query = HistoryListQuery(policy_id=case.policy_id, window=case.window, kind="SIMULATION")
    async with case.database.sessions() as session:
        service = HistoryQueryService(session)
        own = await service.list(query, case.actor, case.scope)
        assert [item.run_id for item in own.items] == [case.simulation_id]
        other = await service.list(query, other_actor, case.scope)
        assert other.items == []
        with pytest.raises(DomainError) as denied:
            await service.trace(
                HistoryTraceQuery(
                    **query.model_dump(exclude={"limit", "cursor"}), run_id=case.simulation_id
                ),
                other_actor,
                case.scope,
            )
        assert denied.value.code == "HISTORY_SAMPLE_NOT_FOUND"
