"""以随机命名空间验证真实 MySQL/Redis 的并发额度及投递查询兼容性。"""

import asyncio
from types import SimpleNamespace

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import event, select

from agent_platform.bootstrap.broker import BrokerOptions
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.applications import budgets
from agent_platform.modules.applications.budgets import ApplicationBudgetService, RedisBudget
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import ApplicationRateBucket
from agent_platform.modules.deliveries.models import DeliveryStatus, ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery, DeliverySummary
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_concurrent_skew_uses_full_budget_across_redis_failover(monkeypatch):
    """降级进程全打同一片，正常进程继续走 Lua。跨实例不能早拒或发出两份容量。"""
    settings = Settings()
    primary = Database(settings)
    fallback = Database(settings)
    redis = RedisBudget(settings, BrokerOptions())
    namespace = f"global-fixture-{new_id()}"
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_BUCKET_PREFIX", namespace)
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_BURST", 20)
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_REQUESTS", 10)
    monkeypatch.setattr(budgets, "secrets", SimpleNamespace(randbelow=lambda size: 0))
    online = ApplicationBudgetService(primary, redis)
    offline = ApplicationBudgetService(fallback)
    key = redis.prefix + namespace + ":api"
    try:
        # 先由降级进程耗尽首片，再确认偏斜仍可使用其他分片。
        for _ in range(4):
            await offline.charge(token=False)
        results = await asyncio.gather(
            *((online if i % 2 else offline).charge(token=False) for i in range(32)),
            return_exceptions=True,
        )
        assert results.count(None) == 16
        assert sum(isinstance(r, DomainError) and r.status_code == 429 for r in results) == 16
        assert await redis.client.hget(key, "turn") == b"6"
        # 模拟丢键，只删除测试专用入口键。回切仍由持久桶拒绝。
        await redis.client.delete(key)
        with pytest.raises(DomainError) as limited:
            await online.charge(token=False)
        assert limited.value.status_code == 429
        async with primary.sessions() as session:
            rows = list(
                await session.scalars(
                    select(ApplicationRateBucket).where(
                        ApplicationRateBucket.key.startswith(namespace + ":api:")
                    )
                )
            )
            assert len(rows) == 10
            assert all(0 <= row.tokens < 1 for row in rows)
    finally:
        await redis.close()
        await primary.close()
        await fallback.close()


async def test_warm_redis_path_only_locks_one_shard_and_skips_upsert(monkeypatch):
    """实际捕获热路径 SQL 和参数，断言未重复初始化且选择 Lua 返回的分片。"""
    settings = Settings()
    database = Database(settings)
    redis = RedisBudget(settings, BrokerOptions())
    namespace = f"global-fixture-{new_id()}"
    monkeypatch.setattr(ApplicationLimits, "GLOBAL_BUCKET_PREFIX", namespace)
    service = ApplicationBudgetService(database, redis)
    statements = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append((statement, parameters))

    try:
        for _ in range(service.SHARDS):
            await service.charge(token=False)
        event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
        await service.charge(token=False)
        assert not any("INSERT" in sql for sql, _ in statements)
        assert [list(params) for sql, params in statements if "FOR UPDATE" in sql] == [
            [namespace + ":api:0"]
        ]
        assert sum("UPDATE application_rate_bucket" in sql for sql, _ in statements) == 1
    finally:
        await redis.close()
        await database.close()


async def _deliveries(database: Database, actor: Actor, size: int) -> None:
    """按创建时间相同、主键倒序的检索顺序对样本编号。"""
    now = utcnow()
    async with database.sessions.begin() as session:
        run = Run(
            tenant_id=actor.tenant_id,
            actor_id=actor.internal_id,
            client_id=actor.internal_id,
            scenario="search",
            request_id=new_id(),
            input_digest="a" * 64,
            bundle_digest="b" * 64,
            inputs={},
            bundle={},
            as_of_time=now,
            next_attempt_at=now,
            status=RunStatus.SUCCEEDED,
        )
        session.add(run)
        await session.flush()
        for index in reversed(range(size)):
            hit = index in {0, 511, 512, 1023, 1024, 5001, 5004}
            session.add(
                ResultDelivery(
                    tenant_id=actor.tenant_id,
                    actor_id=actor.internal_id,
                    run_id=run.id,
                    output_id=str(index),
                    kind="http",
                    event_id=new_id(),
                    target={},
                    payload={"result": {"text": "前缀AB%_CD后缀" if hit else "ABZZCD"}},
                    payload_digest="c" * 64,
                    max_attempts=2,
                    next_attempt_at=now,
                    deadline=now,
                    created_at=now,
                    status=DeliveryStatus.SENT,
                )
            )
            if index % 256 == 0:
                await session.flush()


async def test_message_search_across_5000_candidates_and_tenant_boundary():
    """同一时间戳跨批翻页、字面通配符、末批主键和越界空页均有精确总数。"""
    database = Database(Settings())
    try:
        actor = await persisted_actor(
            database, ActorFixtureOptions(tenant_id="search-" + new_id(), is_admin=True)
        )
        other = await persisted_actor(
            database, ActorFixtureOptions(tenant_id="search-" + new_id(), is_admin=True)
        )
        await _deliveries(database, actor, 5005)
        await _deliveries(database, other, 1)
        service = DeliveryService(database)
        for offset, expected in [
            (0, ["0", "511", "512"]),
            (3, ["1023", "1024", "5001"]),
            (6, ["5004"]),
            (7, []),
        ]:
            result = await service.list(
                DeliveryQuery(message="AB%_CD", offset=offset, limit=3), actor
            )
            assert result["total"] == 7
            items = [DeliverySummary.model_validate(row) for row in result["items"]]
            assert [item.output_id for item in items] == expected
            assert all("AB%_CD" in item.message_preview for item in items)
        all_hits = await service.list(DeliveryQuery(message="AB", offset=5002, limit=3), actor)
        assert all_hits["total"] == 5005
        assert [row["output_id"] for row in all_hits["items"]] == ["5002", "5003", "5004"]
        denied = actor.model_copy(update={"permissions": frozenset({Permission.READ})})
        with pytest.raises(DomainError) as forbidden:
            await service.list(DeliveryQuery(message="AB"), denied)
        assert forbidden.value.status_code == 403
        async with database.engine.connect() as connection:
            assert await connection.get_isolation_level() == "READ COMMITTED"
    finally:
        await database.close()
