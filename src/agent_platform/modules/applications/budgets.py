"""ORM持久令牌桶与接受并发；全实例共享，不等待外部I/O且无永久占用。"""

import asyncio
import secrets
from dataclasses import dataclass
from typing import Final

from redis.asyncio import Redis, RedisCluster
from redis.exceptions import RedisClusterException, RedisError
from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from agent_platform.bootstrap.broker import BrokerOptions
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import ApplicationRateBucket
from agent_platform.modules.applications.schemas import ApplicationAccessContext
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class BucketCharge:
    """只接受服务端固定的有限桶键，禁止按token或请求创建无界条目。"""

    key: str
    rate: int
    capacity: int


class RedisBudget:
    """同槽脚本先验全部余额再扣，拒绝不占 MySQL 连接。异常不切换到独立额度。"""

    SCRIPT: Final = """
    local t = redis.call('TIME')
    local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
    local balances = {}
    for i, key in ipairs(KEYS) do
        local state = redis.call('HMGET', key, 'tokens', 'at')
        local capacity = tonumber(ARGV[i*2])
        local rate = tonumber(ARGV[i*2-1])
        local elapsed = math.max(0, now - (tonumber(state[2]) or now))
        local balance = math.min(capacity, (tonumber(state[1]) or capacity) + elapsed * rate)
        if balance < 1 then return 0 end
        balances[i] = balance - 1
    end
    for i, key in ipairs(KEYS) do
        redis.call('HSET', key, 'tokens', balances[i], 'at', now)
        redis.call('EXPIRE', key, math.ceil(tonumber(ARGV[i*2])/tonumber(ARGV[i*2-1])))
    end
    return 1
    """

    def __init__(self, settings: Settings, options: BrokerOptions) -> None:
        self.timeout = settings.budget_timeout_seconds
        self.prefix = f"ap:{{{options.broker_hash_tag}}}:rate:"
        self.client: Redis | RedisCluster
        if options.broker_cluster_enabled:
            self.client = RedisCluster.from_url(
                settings.redis_url,
                socket_connect_timeout=self.timeout,
                socket_timeout=self.timeout,
                max_connections=settings.budget_connections,
                dynamic_startup_nodes=False,
            )
        else:
            self.client = Redis.from_url(
                settings.redis_url,
                socket_connect_timeout=self.timeout,
                socket_timeout=self.timeout,
                max_connections=settings.budget_connections,
            )

    async def allow(self, charges: list[BucketCharge]) -> bool:
        """只授予继续检查持久余额的资格。脚本响应丢失时仍由同一组持久桶兜底。"""
        keys = [self.prefix + charge.key for charge in charges]
        args = [
            value
            for charge in charges
            for value in (charge.rate / ApplicationLimits.RATE_PERIOD_SECONDS, charge.capacity)
        ]
        try:
            async with asyncio.timeout(self.timeout):
                return bool(
                    await self.client.execute_command("EVAL", self.SCRIPT, len(keys), *keys, *args)
                )
        except (RedisError, RedisClusterException, TimeoutError, OSError):
            return True

    async def close(self) -> None:
        """随 API 进程释放连接。"""
        await self.client.aclose()


class ApplicationBudgetService:
    """全局桶受控幂等懒建；其余缺桶或数据库不可用失败关闭。"""

    SHARDS: Final = 10
    TOKEN_SCALE: Final = 12  # 与持久桶 DECIMAL(18, 12) 保持一致。

    def __init__(self, database: Database, redis: RedisBudget | None = None) -> None:
        self.database, self.redis = database, redis

    @classmethod
    def _shard(cls, charge: BucketCharge, index: int) -> BucketCharge:
        """大桶按固定份额切分。小额度和应用桶完整保留，防止四舍五入扩容。"""
        if (
            charge.key.startswith("application:")
            or not charge.key.endswith(":api")
            or charge.capacity % cls.SHARDS
            or charge.rate % cls.SHARDS
        ):
            return charge
        return BucketCharge(
            key=f"{charge.key}:{index}",
            rate=charge.rate // cls.SHARDS,
            capacity=charge.capacity // cls.SHARDS,
        )

    async def charge(
        self,
        *,
        token: bool,
        access: ApplicationAccessContext | None = None,
        include_global: bool = True,
    ) -> None:
        """按固定键排序锁桶，补充和扣除同事务；拒绝不留下负数计数。"""
        purpose = "token" if token else "api"
        charges = (
            [
                BucketCharge(
                    key=f"{ApplicationLimits.GLOBAL_BUCKET_PREFIX}:{purpose}",
                    rate=ApplicationLimits.GLOBAL_REQUESTS,
                    capacity=ApplicationLimits.GLOBAL_BURST,
                )
            ]
            if include_global
            else []
        )
        if access is not None:
            rate = (
                access.budgets.token_requests_per_minute
                if token
                else access.budgets.requests_per_minute
            )
            charges.extend(
                [
                    BucketCharge(
                        key=f"tenant:{access.actor.tenant_id}:{purpose}",
                        rate=ApplicationLimits.TENANT_REQUESTS,
                        capacity=ApplicationLimits.TENANT_BURST,
                    ),
                    BucketCharge(
                        key=f"application:{access.application_id}:{purpose}",
                        rate=rate,
                        capacity=min(access.budgets.burst, rate) if token else access.budgets.burst,
                    ),
                ]
            )
        if not token and self.redis is not None and not await self.redis.allow(charges):
            raise DomainError("APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429)
        # Redis 丢键、部分副本断连或回切都不允许获得第二份突发额度。
        # 一次请求只锁一个分片，热点分片空时保守拒绝，不跨分片借用。
        shard = secrets.randbelow(self.SHARDS)
        ordered = sorted(charges, key=lambda item: item.key)
        selected = [self._shard(item, shard) for item in ordered]
        if not selected:
            return
        # 应用桶与旧 token 租户桶由管理事务初始化，其余固定分片仅在首次命中时创建。
        lazy = [
            {"key": charge.key, "tokens": charge.capacity, "updated_at": func.utc_timestamp(6)}
            for original, charge in zip(ordered, selected, strict=True)
            if charge.key != original.key
            or charge.key.startswith(f"{ApplicationLimits.GLOBAL_BUCKET_PREFIX}:")
        ]
        async with self.database.sessions.begin() as session:
            if lazy:
                await session.execute(
                    mysql_insert(ApplicationRateBucket).values(lazy)
                    .on_duplicate_key_update(key=ApplicationRateBucket.key)
                )
            # 按主键有序批量加锁，全部拿到后只读一次数据库时间，避免锁等待虚增额度。
            locked = await session.scalars(
                select(ApplicationRateBucket)
                .where(ApplicationRateBucket.key.in_([charge.key for charge in selected]))
                .order_by(ApplicationRateBucket.key)
                .with_for_update()
            )
            balances = {row.key: row for row in locked}
            now = await database_now(session)
            for charge in selected:
                row = balances.get(charge.key)
                if row is None:
                    raise DomainError("BUDGET_UNAVAILABLE", "共享调用预算未初始化", 503)
                elapsed = max(0, (now - row.updated_at).total_seconds())
                available = min(
                    float(charge.capacity),
                    row.tokens + elapsed * charge.rate / ApplicationLimits.RATE_PERIOD_SECONDS,
                )
                if available < 1:
                    raise DomainError("APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429)
                row.tokens = round(available - 1, self.TOKEN_SCALE)
                row.updated_at = now
