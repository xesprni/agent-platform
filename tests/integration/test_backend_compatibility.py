"""以随机命名空间验证真实 MySQL/Redis 的并发额度及投递查询兼容性。"""

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from agent_platform.bootstrap.broker import BrokerOptions
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.applications import budgets
from agent_platform.modules.applications.budgets import ApplicationBudgetService, RedisBudget
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import ApplicationRateBucket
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
