"""真实 Redis 缓存验收：写后可见、负缓存、到期及故障回源。"""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr
from test_managed_lists import list_command
from test_managed_lists import list_environment as list_environment

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.lists.cache import ListCacheOptions, RedisListCache
from agent_platform.modules.lists.contracts import (
    CreateListEntryCommand,
    DeleteListEntryCommand,
    MatchListQuery,
    UpdateListCommand,
    UpdateListEntryCommand,
)
from agent_platform.modules.lists.query import ListQueryService
from agent_platform.modules.lists.service import ListService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class ObservedRedisCache(RedisListCache):
    """只记录真实 Redis 命中次数，不替代缓存协议或数据库。"""

    def __init__(self, options: ListCacheOptions) -> None:
        super().__init__(options)
        self.hits = 0

    async def get(self, key):
        value = await super().get(key)
        if value is not None:
            self.hits += 1
        return value


def cache_options() -> ListCacheOptions:
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_REDIS_PORT")
    if not env_file or not expected_port:
        pytest.skip("需要显式隔离QA配置和Redis端口")
    settings = Settings(_env_file=env_file)
    url = urlsplit(settings.redis_url)
    assert url.hostname == "127.0.0.1" and url.port == int(expected_port)
    return ListCacheOptions(enabled=True, url=SecretStr(settings.redis_url), ttl_seconds=10)


async def test_real_cache_mutations_negative_cache_and_expiration(list_environment):
    database, actor = list_environment
    cache = ObservedRedisCache(cache_options())
    query = ListQueryService(database, cache)
    match = MatchListQuery(values={"merchant_id": "m", "device_id": "d"})
    try:
        async with database.sessions() as session:
            row = await ListService(session).create(list_command(), actor)
        assert not (await query.match(row.id, match, actor)).matched
        assert not (await query.match(row.id, match, actor)).matched
        assert cache.hits == 1
        async with database.sessions() as session:
            entry = await ListService(session).create_entry(
                row.id, CreateListEntryCommand(values={**match.values, "priority_level": 1}), actor
            )
        assert (await query.match(row.id, match, actor)).matched
        await query.match(row.id, match, actor)
        assert cache.hits == 2
        async with database.sessions() as session:
            entry = await ListService(session).update_entry(
                row.id,
                entry.id,
                UpdateListEntryCommand(
                    expected_revision=1, values={**match.values, "priority_level": 9}
                ),
                actor,
            )
        assert (await query.match(row.id, match, actor)).values["priority_level"] == 9
        async with database.sessions() as session:
            entry = await ListService(session).update_entry(
                row.id, entry.id, UpdateListEntryCommand(expected_revision=2, enabled=False), actor
            )
        assert not (await query.match(row.id, match, actor)).matched
        async with database.sessions() as session:
            await ListService(session).delete_entry(
                row.id, entry.id, DeleteListEntryCommand(expected_revision=3), actor
            )
            entry = await ListService(session).create_entry(
                row.id,
                CreateListEntryCommand(
                    values=match.values, expires_at=datetime.now(UTC) + timedelta(milliseconds=250)
                ),
                actor,
            )
        assert (await query.match(row.id, match, actor)).matched
        await asyncio.sleep(0.3)
        assert not (await query.match(row.id, match, actor)).matched
        async with database.sessions() as session:
            await ListService(session).update(
                row.id, UpdateListCommand(expected_revision=1, enabled=False), actor
            )
        with pytest.raises(DomainError) as disabled:
            await query.match(row.id, match, actor)
        assert disabled.value.code == "LIST_DISABLED"
    finally:
        await cache.close()


async def test_connection_failure_and_disabled_cache_keep_same_business_result(list_environment):
    database, actor = list_environment
    options = ListCacheOptions(
        enabled=True, url=SecretStr("redis://127.0.0.1:1/0"), timeout_seconds=0.02
    )
    failing = RedisListCache(options)
    match = MatchListQuery(values={"merchant_id": "m", "device_id": "d"})
    try:
        async with database.sessions() as session:
            row = await ListService(session).create(list_command(), actor)
            await ListService(session).create_entry(
                row.id, CreateListEntryCommand(values=match.values), actor
            )
        uncached = await ListQueryService(database).match(row.id, match, actor)
        unavailable = await ListQueryService(database, failing).match(row.id, match, actor)
        assert uncached.matched and unavailable.matched
        assert (
            uncached.values == unavailable.values
            and uncached.data_revision == unavailable.data_revision
        )
    finally:
        await failing.close()


async def test_old_result_refill_cannot_poison_new_generation(list_environment):
    database, actor = list_environment
    cache = RedisListCache(cache_options())
    query = ListQueryService(database, cache)
    match = MatchListQuery(values={"merchant_id": "m", "device_id": "d"})
    try:
        async with database.sessions() as session:
            row = await ListService(session).create(list_command(), actor)
            entry = await ListService(session).create_entry(
                row.id, CreateListEntryCommand(values=match.values), actor
            )
        previous = await query.match(row.id, match, actor)
        old_key = query._key(
            actor.tenant_id,
            row.id,
            previous.data_revision,
            previous.contract_digest,
            previous.query_digest,
        )
        async with database.sessions() as session:
            await ListService(session).update_entry(
                row.id, entry.id, UpdateListEntryCommand(expected_revision=1, enabled=False), actor
            )
        # 模拟旧查询在新写提交后才回填；真实 Redis 旧 key 仍存在。
        await cache.put(old_key, previous)
        assert (await cache.get(old_key)).matched
        current = await query.match(row.id, match, actor)
        assert not current.matched and current.data_revision > previous.data_revision
    finally:
        await cache.close()
