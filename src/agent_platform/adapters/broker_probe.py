"""管理台 Broker 探针。按固定路由读取 Redis 队列长度，采集失败只影响本次观测。"""

import asyncio
from time import perf_counter
from typing import Final

from kombu.transport.redis import Channel
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis, RedisCluster
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisClusterException, RedisError

from agent_platform.bootstrap.broker import BrokerOptions, TaskQueue
from agent_platform.bootstrap.valkey import ValkeyClusterConfig


class QueueDepth(BaseModel):
    """待领取消息数；null 表示本次无法获得该队列全部优先级桶的长度。"""

    name: TaskQueue
    pending: int | None = Field(ge=0)


class BrokerNodeMetrics(BaseModel):
    """接收探针的 Broker 节点已用内存和客户端数；单项不可观测时留空。"""

    used_memory_bytes: int | None = Field(default=None, ge=0)
    connected_clients: int | None = Field(default=None, ge=0)


class BrokerProbe:
    """API 进程复用有界连接池；分片时入口 PING 与同槽队列查询分别路由。"""

    CONNECTIONS: Final = 2
    ERRORS: Final = (RedisError, RedisClusterException, OSError, TimeoutError, ValueError)

    def __init__(self, url: str, timeout: float, options: BrokerOptions | None = None) -> None:
        self._url = url
        try:
            self._options: BrokerOptions | None = options or BrokerOptions()
        except ValidationError:
            # Worker 的队列键配置错误时继续提供 API、入口 PING 和其余诊断。
            self._options = None
        self._timeout = timeout
        self._budget = asyncio.Semaphore(self.CONNECTIONS)
        self._seed: Redis | None = None
        self._cluster: RedisCluster | None = None

    def _seed_client(self) -> Redis:
        if self._seed is None:
            self._seed = Redis.from_url(
                self._url,
                max_connections=self.CONNECTIONS,
                socket_connect_timeout=self._timeout,
                socket_timeout=self._timeout,
            )
        return self._seed

    def _queue_client(self, options: BrokerOptions) -> Redis | RedisCluster:
        if not options.broker_cluster_enabled:
            return self._seed_client()
        if self._cluster is None:
            ValkeyClusterConfig.validate_url(self._url)
            self._cluster = RedisCluster.from_url(
                self._url,
                max_connections=self.CONNECTIONS,
                socket_connect_timeout=self._timeout,
                socket_timeout=self._timeout,
                dynamic_startup_nodes=False,
                retry=Retry(NoBackoff(), 0),
            )
        return self._cluster

    async def ping_ms(self) -> int | None:
        """记录一次入口 PING 往返耗时，单位毫秒，失败返回 null。"""
        started = perf_counter()
        try:
            async with asyncio.timeout(self._timeout), self._budget:
                if await self._seed_client().ping():
                    return round((perf_counter() - started) * 1000)
        except self.ERRORS:
            pass
        return None

    async def node_metrics(self) -> BrokerNodeMetrics:
        """在同一入口连接读取 INFO 的两个固定分区。只返回本节点数值，失败独立于 PING 和队列深度。"""
        try:
            async with asyncio.timeout(self._timeout), self._budget:
                async with self._seed_client().pipeline(transaction=False) as pipe:
                    pipe.info("memory")
                    pipe.info("clients")
                    memory, clients = await pipe.execute(raise_on_error=False)
        except self.ERRORS:
            return BrokerNodeMetrics()
        return BrokerNodeMetrics(
            used_memory_bytes=self._info_count(memory, "used_memory"),
            connected_clients=self._info_count(clients, "connected_clients"),
        )

    @staticmethod
    def _info_count(section: object, field: str) -> int | None:
        value = section.get(field) if isinstance(section, dict) else None
        return value if type(value) is int and value >= 0 else None

    async def queues(self) -> list[QueueDepth]:
        """一次流水线获取全部 LLEN。单桶失败使该队列计数未知，整次超时则全部未知。"""
        counts = self.unknown_queues()
        if self._options is None:
            return counts
        try:
            async with asyncio.timeout(self._timeout), self._budget:
                async with self._queue_client(self._options).pipeline(transaction=False) as pipe:
                    for queue in TaskQueue:
                        base = self._options.key_prefix + queue
                        for priority in Channel.priority_steps:
                            # 对应锁版 Kombu Channel._q_for_pri 的零优先级及分桶键格式。
                            pipe.llen(f"{base}{Channel.sep}{priority}" if priority else base)
                    lengths = await pipe.execute(raise_on_error=False)
        except self.ERRORS:
            return counts

        bins = len(Channel.priority_steps)
        for index, count in enumerate(counts):
            group = lengths[index * bins : (index + 1) * bins]
            if len(group) == bins and all(isinstance(value, int) for value in group):
                count.pending = sum(group)
        return counts

    @staticmethod
    def unknown_queues() -> list[QueueDepth]:
        """保留固定的部署路由；不可观测时不推断为零。"""
        return [QueueDepth(name=queue, pending=None) for queue in TaskQueue]

    async def close(self) -> None:
        """随 API 生命周期在本事件循环释放入口和分片客户端。"""
        if self._seed is not None:
            await self._seed.aclose()
        if self._cluster is not None:
            await self._cluster.aclose()
