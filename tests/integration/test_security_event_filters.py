"""安全审计筛选在真实MySQL中的租户、分页与带时区时间边界。"""

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from agent_platform.api.security.schemas import SecurityEventFilters
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.security import SecurityEventQuery, SecurityEventReader
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import AuthorizationMode
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def audit_filters() -> AsyncIterator[tuple[Database, Actor, str]]:
    """只有明确隔离QA配置才写入随机测试租户，不回退默认数据库。"""
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    if not env_file:
        pytest.skip("需要显式AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE隔离配置")
    database = Database(Settings(_env_file=env_file))
    tenant_id = f"audit-filter-{new_id()}"
    application_id = new_id()
    async with database.sessions.begin() as session:
        identity = Identity(
            tenant_id=tenant_id,
            username="audit-reader",
            kind="human",
            is_admin=True,
            authz_mode=AuthorizationMode.SIMPLE,
            permissions=[],
        )
        session.add(identity)
        await session.flush()
        actor = await AuthorizationReader(session).actor(identity)
        base = datetime(2026, 10, 29, 0, 0)
        for minutes, app_id, actor_id, tenant in [
            (0, application_id, identity.id, tenant_id),
            (10, application_id, identity.id, tenant_id),
            (30, application_id, identity.id, tenant_id),
            (5, new_id(), identity.id, tenant_id),
            (5, application_id, None, tenant_id),
            (5, application_id, None, f"foreign-{new_id()}"),
        ]:
            session.add(
                AuditRecord(
                    tenant_id=tenant,
                    actor_id=actor_id,
                    application_id=app_id,
                    category="security",
                    action="security.synthetic.filter",
                    resource_id=new_id(),
                    outcome="success",
                    trace_id="synthetic-filter-trace",
                    created_at=base + timedelta(minutes=minutes),
                    payload={},
                )
            )
    try:
        yield database, actor, application_id
    finally:
        await database.close()


async def test_exact_filters_share_count_and_page_predicate(
    audit_filters: tuple[Database, Actor, str],
) -> None:
    """UTC+8输入按真实UTC筛选，分页总量不包含匿名、其他应用或越界时间。"""
    database, actor, application_id = audit_filters
    query = SecurityEventFilters(
        actor_id=actor.id,
        application_id=application_id,
        trace_id="synthetic-filter-trace",
        created_from=datetime(2026, 10, 29, 8, 0, tzinfo=timezone(timedelta(hours=8))),
        created_to=datetime(2026, 10, 29, 8, 10, tzinfo=timezone(timedelta(hours=8))),
        limit=1,
        offset=1,
    ).to_query()
    async with database.sessions() as session:
        page = await SecurityEventReader(session).page(query, actor)
        assert page.total == 2 and len(page.items) == 1
        assert page.items[0].actor_id == actor.id
        assert page.items[0].created_at == datetime(2026, 10, 29, 0, 0, tzinfo=UTC)
        without_actor = await SecurityEventReader(session).page(
            SecurityEventQuery(
                application_id=application_id,
                trace_id=query.trace_id,
                created_from=query.created_from,
                created_to=query.created_to,
            ),
            actor,
        )
        assert without_actor.total == 3
        assert sum(item.actor_id is None for item in without_actor.items) == 1


async def test_invalid_range_and_identifier_cannot_broaden_audit_filter(
    audit_filters: tuple[Database, Actor, str],
) -> None:
    """无时区、逆序与坏应用标识明确拒绝，不转成查询全部匿名应用。"""
    database, actor, _ = audit_filters
    async with database.sessions() as session:
        reader = SecurityEventReader(session)
        for query in [
            SecurityEventQuery(created_from=datetime(2026, 10, 29)),
            SecurityEventQuery(
                created_from=datetime(2026, 10, 30, tzinfo=UTC),
                created_to=datetime(2026, 10, 29, tzinfo=UTC),
            ),
            SecurityEventQuery(application_id="invalid-public-id"),
        ]:
            with pytest.raises(DomainError) as failure:
                await reader.page(query, actor)
            assert failure.value.status_code == 422
        assert await session.scalar(select(Identity.id).where(Identity.uid == actor.id)) is not None
