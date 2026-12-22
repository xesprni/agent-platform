"""组件页只读探针的回归测试，覆盖优先级分桶、集群路由、观测降级和权限范围。"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from cryptography.fernet import Fernet
from kombu.transport.redis import Channel
from pydantic import SecretStr
from redis.asyncio import Redis, RedisCluster
from redis.exceptions import ResponseError

from agent_platform.adapters.broker_probe import BrokerProbe
from agent_platform.bootstrap.broker import BrokerOptions, TaskQueue
from agent_platform.bootstrap.component_status import (
    ComponentKey,
    ComponentMonitor,
    ComponentState,
    SystemComponentStatus,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.entrypoints.runtime_health import CombinedHealthSettings, RuntimeHealth
from agent_platform.modules.identity.schemas import Actor, HumanPermissions
from agent_platform.shared.observability.prometheus_http import HttpPrometheusMetrics


def mock_pipeline(client):
    pipeline = MagicMock()
    pipeline.__aenter__.return_value = pipeline
    pipeline.execute = AsyncMock()
    client.pipeline.return_value = pipeline
    return pipeline


@pytest.mark.parametrize("cluster", [False, True])
async def test_queue_depth_uses_worker_priority_buckets_and_key_prefix(monkeypatch, cluster):
    seed = Mock(spec=Redis)
    seed.ping = AsyncMock(return_value=True)
    seed.aclose = AsyncMock()
    owner = Mock(spec=RedisCluster)
    owner.aclose = AsyncMock()
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=seed))
    monkeypatch.setattr(RedisCluster, "from_url", Mock(return_value=owner))

    client = owner if cluster else seed
    pipe = mock_pipeline(client)
    # 第一条队列只有高优先级桶有消息，第二条有一个桶读取失败，第三条全部为空。
    pipe.execute.return_value = [0, 1, 2, 4, 0, ResponseError("denied"), 0, 0, 0, 0, 0, 0]
    options = BrokerOptions(_env_file=None, broker_cluster_enabled=cluster, broker_hash_tag="ops")
    probe = BrokerProbe("redis://localhost/0", 1, options)
    try:
        assert await probe.ping_ms() is not None
        counts = await probe.queues()
        assert {row.name: row.pending for row in counts} == {"rule": 7, "agent": None, "control": 0}
        client.pipeline.assert_called_once_with(transaction=False)
        pipe.execute.assert_awaited_once_with(raise_on_error=False)
        # 直接比对安装的 Kombu 入队键，避免测试重复监控侧的键名推导。
        channel = object.__new__(Channel)
        prefix = "{ops}:" if cluster else ""
        assert pipe.llen.call_args_list == [
            call(prefix + channel._q_for_pri(queue, pri))
            for queue in TaskQueue
            for pri in channel.priority_steps
        ]
        if cluster:
            seed.pipeline.assert_not_called()
    finally:
        await probe.close()
    seed.aclose.assert_awaited_once()
    assert owner.aclose.await_count == int(cluster)


async def test_queue_timeout_and_ping_permission_are_independent(monkeypatch):
    seed = Mock(spec=Redis)
    seed.ping = AsyncMock(side_effect=ResponseError("NOPERM"))
    pipe = mock_pipeline(seed)
    pipe.execute.return_value = [0] * (len(TaskQueue) * len(Channel.priority_steps))
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=seed))
    probe = BrokerProbe("redis://localhost/0", 0.02, BrokerOptions(broker_cluster_enabled=False))
    ping, queues = await asyncio.gather(probe.ping_ms(), probe.queues())
    assert ping is None and [row.pending for row in queues] == [0, 0, 0]

    async def stalled(*, raise_on_error):
        await asyncio.Event().wait()

    seed.ping = AsyncMock(return_value=True)
    pipe.execute.side_effect = stalled
    ping, queues = await asyncio.gather(probe.ping_ms(), probe.queues())
    assert ping is not None and [row.pending for row in queues] == [None, None, None]


async def test_invalid_worker_keyspace_preserves_api_and_broker_ping(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM_WORKER_BROKER_HASH_TAG", "{bad-key}")
    seed = Mock(spec=Redis)
    seed.ping = AsyncMock(return_value=True)
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=seed))
    probe = BrokerProbe("redis://localhost/0", 1)
    assert await probe.ping_ms() is not None
    assert [row.pending for row in await probe.queues()] == [None, None, None]
    seed.pipeline.assert_not_called()


async def test_broker_node_info_uses_only_seed_and_keeps_readable_sections(monkeypatch):
    seed = Mock(spec=Redis)
    pipeline = mock_pipeline(seed)
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=seed))
    cluster = Mock()
    monkeypatch.setattr(RedisCluster, "from_url", cluster)
    probe = BrokerProbe("redis://localhost/0", 1, BrokerOptions(broker_cluster_enabled=True))
    pipeline.execute.return_value = [{"used_memory": 1024}, {"connected_clients": 0}]
    metrics = await probe.node_metrics()
    assert metrics.used_memory_bytes == 1024 and metrics.connected_clients == 0
    assert pipeline.info.call_args_list == [call("memory"), call("clients")]
    pipeline.execute.assert_awaited_once_with(raise_on_error=False)
    cluster.assert_not_called()

    pipeline.execute.return_value = [ResponseError("NOPERM"), {"connected_clients": 3}]
    metrics = await probe.node_metrics()
    assert metrics.used_memory_bytes is None and metrics.connected_clients == 3
    pipeline.execute.side_effect = TimeoutError()
    metrics = await probe.node_metrics()
    assert metrics.used_memory_bytes is None and metrics.connected_clients is None


async def test_foreign_tenant_admin_can_check_components_without_sampling_shared_queues(
    monkeypatch,
):
    database = Mock()
    database.engine.url.database = "component_test"
    settings = Settings(
        _env_file=None,
        bootstrap_tenant_id="deployment",
        secret_key=SecretStr("synthetic-component-status-probe-secret"),
        credential_key=SecretStr(Fernet.generate_key().decode()),
    )
    monitor = ComponentMonitor(
        database, settings, RuntimeHealth(CombinedHealthSettings()), HttpPrometheusMetrics()
    )
    database_down = SystemComponentStatus(
        key=ComponentKey.DATABASE, state=ComponentState.UNAVAILABLE, detail="测试连接不可用。"
    )
    monkeypatch.setattr(monitor, "_database_status", AsyncMock(return_value=database_down))
    monkeypatch.setattr(monitor._broker, "ping_ms", AsyncMock(return_value=0))
    read_queues = AsyncMock()
    monkeypatch.setattr(monitor._broker, "queues", read_queues)
    read_node = AsyncMock()
    monkeypatch.setattr(monitor._broker, "node_metrics", read_node)
    foreign = Actor(
        id="operator",
        internal_id=1,
        tenant_id="other",
        username="operator",
        permissions=HumanPermissions.ADMIN,
    )
    report = await monitor.inspect(foreign)
    assert {row.key for row in report.components} == set(ComponentKey)
    assert [row.pending for row in report.queues] == [None, None, None]
    assert report.metrics is None
    read_queues.assert_not_awaited()
    read_node.assert_not_awaited()
