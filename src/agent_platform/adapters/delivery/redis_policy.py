"""Redis结果目标的只读能力校验；追加去重要求事件回执不能被内存淘汰。"""

import asyncio
import time
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

from redis.asyncio import ConnectionPool, Redis
from redis.exceptions import ResponseError

from agent_platform.shared.contracts import DomainError


@dataclass
class _Probe:
    """随连接池退役自动释放，不跨租户、凭据代次或事件循环共享。"""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    valid_until: float = 0


_probes: WeakKeyDictionary[ConnectionPool, _Probe] = WeakKeyDictionary()


async def validate_redis_target(client: Redis, *, ttl_seconds: float = 0) -> None:
    """仅发送路径短时复用成功的探测，管理端校验始终获取当前事实。"""
    if ttl_seconds <= 0:
        await _validate(client)
        return
    probe = _probes.setdefault(client.connection_pool, _Probe())
    async with probe.lock:
        if probe.valid_until > time.monotonic():
            return
        await _validate(client)
        probe.valid_until = time.monotonic() + ttl_seconds


async def _validate(client: Redis) -> None:
    """写入前校验独立实例和noeviction；探测拒绝不伪装成写入结果未知。"""
    try:
        async with client.pipeline(transaction=False) as pipeline:
            pipeline.info("cluster")
            pipeline.info("memory")
            cluster, memory = await pipeline.execute()
    except ResponseError:
        raise DomainError(
            "REDIS_CAPABILITY_UNAVAILABLE",
            "无法校验 Redis 集群和淘汰策略，请检查目标账号 INFO 权限",
        ) from None
    if cluster.get("cluster_enabled") != 0:
        raise DomainError("REDIS_CLUSTER_UNSUPPORTED", "结果投递当前仅支持独立 Redis 端点")
    if memory.get("maxmemory_policy") != "noeviction":
        raise DomainError("REDIS_DEDUP_UNSAFE", "Redis 目标需使用 noeviction 保留去重证据")
