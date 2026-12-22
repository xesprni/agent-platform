"""Redis结果目标的只读能力校验；追加去重要求事件回执不能被内存淘汰。"""

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from agent_platform.shared.contracts import DomainError


async def validate_redis_target(client: Redis) -> None:
    """写入前校验独立实例和noeviction；探测拒绝不伪装成写入结果未知。"""
    try:
        cluster = await client.info("cluster")
        memory = await client.info("memory")
    except ResponseError:
        raise DomainError(
            "REDIS_CAPABILITY_UNAVAILABLE",
            "无法校验 Redis 集群和淘汰策略，请检查目标账号 INFO 权限",
        ) from None
    if cluster.get("cluster_enabled") != 0:
        raise DomainError("REDIS_CLUSTER_UNSUPPORTED", "结果投递当前仅支持独立 Redis 端点")
    if memory.get("maxmemory_policy") != "noeviction":
        raise DomainError("REDIS_DEDUP_UNSAFE", "Redis 目标需使用 noeviction 保留去重证据")
