"""真实隔离的 Redis/Valkey 验证：只发送测试 tick，不调用平台 MySQL 或实际任务。"""

import os
import queue
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from celery import Celery
from celery.contrib.testing.app import setup_default_app
from celery.contrib.testing.worker import start_worker
from redis import Redis, RedisCluster

from agent_platform.adapters.valkey_cluster import ValkeyBrokerTransport
from agent_platform.entrypoints.runtime_health import RolePhase
from agent_platform.entrypoints.worker.beat import BeatDefaults, DistributedBeatScheduler

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("cluster", [False, True], ids=["redis", "valkey-cluster"])
def test_competing_schedulers_failover_and_worker_ack(cluster: bool) -> None:
    """共享 Broker 端租约；过期旧主恢复时不能发送，交接期间仍遵守最短入队间隔。"""
    variable = "AGENT_PLATFORM_TEST_VALKEY_CLUSTER_URL" if cluster else "AGENT_PLATFORM_TEST_BEAT_REDIS_URL"
    url = os.environ.get(variable)
    if not url:
        pytest.skip(f"需要独立本机测试 Broker：{variable}")
    assert urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}
    scope = "{" + uuid4().hex + "}:"
    tick_queue = "test-control"
    records: queue.Queue[str] = queue.Queue()
    inspector = RedisCluster.from_url(url) if cluster else Redis.from_url(url)
    with inspector, Celery("beat-integration", broker=url, set_as_current=False) as app:
        app.conf.update(
            broker_transport=ValkeyBrokerTransport.PATH if cluster else "redis",
            broker_transport_options={"global_keyprefix": scope, "socket_timeout": 3},
            beat_schedule={BeatDefaults.ENTRY: {"task": BeatDefaults.TASK, "schedule": 3}},
            agent_platform_beat_lease_seconds=1.5,
            task_default_queue=tick_queue,
            task_default_priority=6,
            task_acks_late=True,
            worker_enable_remote_control=False,
            task_ignore_result=True,
        )

        @app.task(name=BeatDefaults.TASK, bind=True, shared=False, lazy=False)
        def observe(task) -> None:
            records.put(task.request.id)

        first, second = (DistributedBeatScheduler(app) for _ in range(2))
        barrier = Barrier(2, timeout=5)

        def contend(scheduler: DistributedBeatScheduler) -> RolePhase:
            barrier.wait()
            scheduler.tick()
            return scheduler.phase

        # 真实优先级分桶和 global_keyprefix 都由锁版 Kombu 的通道处理。
        queue_key = scope + tick_queue + "\x06\x16" + "6"
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                phases = list(executor.map(contend, (first, second)))
            assert sorted(phases) == sorted((RolePhase.ACTIVE, RolePhase.STANDBY))
            leader, follower = (
                (first, second) if first.phase == RolePhase.ACTIVE else (second, first)
            )
            leader.tick()
            assert inspector.llen(queue_key) == 1
            # 模拟旧主暂停，先单独使租约失效；不能跳过仍有效的发送窗口。
            inspector.delete(scope + tick_queue + ":agent-platform:beat:owner")
            follower.tick()
            assert follower.phase == RolePhase.ACTIVE
            leader.tick()
            assert leader.phase == RolePhase.STANDBY
            assert inspector.llen(queue_key) == 1
            # 真实过期后由仍在线的候选接任，第二次发送分配新 Celery 消息 ID。
            time.sleep(3.1)
            leader.tick()
            assert leader.phase == RolePhase.ACTIVE
            assert inspector.llen(queue_key) == 2
            with (
                setup_default_app(app),
                start_worker(
                    app,
                    perform_ping_check=False,
                    pool="solo",
                    queues=[tick_queue],
                ),
            ):
                assert records.get(timeout=5) != records.get(timeout=5)
            assert inspector.llen(queue_key) == 0
            assert not inspector.exists(scope + "unacked", scope + "unacked_index")
        finally:
            first.close()
            second.close()
            # SCAN 仅检查这个随机前缀，不清理其他队列；集群逐键删除避免跨槽。
            for key in inspector.scan_iter(match=scope + "*"):
                inspector.delete(key)
