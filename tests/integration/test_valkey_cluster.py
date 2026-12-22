"""独立本机多主 Valkey 验收；用随机命名空间，不连接平台 MySQL 或投递业务任务。"""

import os
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from celery import Celery
from kombu import Consumer
from pydantic import SecretStr
from redis import Redis, RedisCluster

from agent_platform.entrypoints.worker.celery_app import app
from agent_platform.modules.lists.cache import ListCacheOptions, RedisListCache
from agent_platform.modules.lists.contracts import ListKind, ListMatchResult

pytestmark = pytest.mark.integration


@pytest.fixture
def cluster_url() -> str:
    url = os.environ.get("AGENT_PLATFORM_TEST_VALKEY_CLUSTER_URL")
    if not url:
        pytest.skip("需要独立的本机多主 Valkey 集群")
    assert urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}
    return url


def test_broker_multiqueue_requeue_and_ack(cluster_url: str) -> None:
    """种子故意不拥有队列槽；测试真实投递、BRPOP、事务重排和 late ack。"""
    assert (
        app.conf.broker_url == cluster_url and app.conf.broker_transport_options["global_keyprefix"]
    )
    with RedisCluster.from_url(cluster_url) as cluster, Redis.from_url(cluster_url) as seed:
        assert len(cluster.get_primaries()) >= 3
        seed_id = seed.execute_command("CLUSTER MYID")
        for _ in range(100):
            prefix = "{" + uuid4().hex + "}:"
            owner = cluster.get_node_from_key(prefix)
            if cluster.get_redis_connection(owner).execute_command("CLUSTER MYID") != seed_id:
                break
        else:
            pytest.fail("未选到需跨节点发现的队列槽")

        # 复用生产应用的传输与路由，使用独立 Celery 池，避免缓存旧连接。
        with Celery("valkey-qa", broker=cluster_url, set_as_current=False) as application:
            application.conf.update(
                broker_transport=app.conf.broker_transport,
                broker_use_ssl=app.conf.broker_use_ssl,
                task_routes=app.conf.task_routes,
                task_default_queue=app.conf.task_default_queue,
                broker_transport_options={
                    **app.conf.broker_transport_options,
                    "global_keyprefix": prefix,
                },
            )
            names = {"rule": "agent_platform.rule", "agent": "agent_platform.agent", "control": "agent_platform.tick"}
            with application.connection_for_read() as connection:
                channel = connection.channel()
                observed = []

                def consume(message):
                    observed.append(message.headers["task"])
                    if len(observed) == 1:
                        message.reject(requeue=True)
                    else:
                        message.ack()

                queues = [application.amqp.queues[name] for name in names]
                try:
                    with Consumer(channel, queues=queues, on_message=consume, accept=["json"]):
                        for task in names.values():
                            application.send_task(task, retry=False, ignore_result=True)
                        for _ in range(len(names) + 1):
                            connection.drain_events(timeout=5)
                    assert sorted(observed) == sorted([*names.values(), observed[0]])
                    assert not cluster.exists(prefix + "unacked", prefix + "unacked_index")
                finally:
                    for queue in queues:
                        queue(channel).delete()
                    channel.close()


async def test_list_cache_routes_across_primaries(cluster_url: str) -> None:
    """分别从三个主分片读回业务缓存，确认 TTL 和存储字节，避免将静默回源视为通过。"""
    cache = RedisListCache(
        ListCacheOptions(
            enabled=True,
            cluster_enabled=True,
            url=SecretStr(cluster_url),
            timeout_seconds=2,
        )
    )
    result = ListMatchResult(
        matched=False,
        list_id=uuid4().hex,
        list_kind=ListKind.BLACK,
        revision=1,
        data_revision=1,
        contract_digest="fixture",
        query_digest="fixture",
        queried_at=datetime.now(UTC),
    )
    with RedisCluster.from_url(cluster_url) as cluster:
        seen = set()
        try:
            for _ in range(100):
                key = f"valkey-qa:{uuid4().hex}"
                node = cluster.get_node_from_key(key)
                if node.name in seen:
                    continue
                await cache.put(key, result)
                try:
                    assert await cache.get(key) == result
                    assert 0 < cluster.pttl(key) <= cache.options.ttl_seconds * 1000
                    seen.add(node.name)
                finally:
                    cluster.delete(key)
                if len(seen) == 3:
                    break
            assert len(seen) == 3
        finally:
            await cache.close()


async def test_unreachable_cluster_returns_cache_miss() -> None:
    """发现端点失联时 redis-py 会抛出独立的集群异常；名单仍可回源。"""
    cache = RedisListCache(
        ListCacheOptions(
            enabled=True,
            cluster_enabled=True,
            url=SecretStr("redis://127.0.0.1:1/0"),
            timeout_seconds=0.05,
        )
    )
    try:
        assert await cache.get("valkey-qa:missing") is None
    finally:
        await cache.close()
