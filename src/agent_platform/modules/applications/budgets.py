"""ORM持久令牌桶与接受并发；全实例共享，不等待外部I/O且无永久占用。"""

import asyncio
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from redis.asyncio import Redis, RedisCluster
from redis.exceptions import RedisClusterException, RedisError
from sqlalchemy import and_, case, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.broker import BrokerOptions
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.upsert import ensure_rows
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import ApplicationRateBucket, RunAccessContext
from agent_platform.modules.applications.schemas import ApplicationAccessContext
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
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
    local turn = 0
    for i, key in ipairs(KEYS) do
        local state = redis.call('HMGET', key, 'tokens', 'at', 'turn')
        if i == 1 then turn = (tonumber(state[3]) or 0) % tonumber(ARGV[#ARGV]) + 1 end
        local capacity = tonumber(ARGV[i*2])
        local rate = tonumber(ARGV[i*2-1])
        local elapsed = math.max(0, now - (tonumber(state[2]) or now))
        local balance = math.min(capacity, (tonumber(state[1]) or capacity) + elapsed * rate)
        if balance < 1 then return 0 end
        balances[i] = balance - 1
    end
    for i, key in ipairs(KEYS) do
        redis.call('HSET', key, 'tokens', balances[i], 'at', now, 'turn', turn)
        redis.call('EXPIRE', key, math.ceil(tonumber(ARGV[i*2])/tonumber(ARGV[i*2-1])))
    end
    return turn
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

    async def reserve(self, charges: list[BucketCharge], shards: int) -> int | None:
        """拒绝抛出 429，放行返回轮转分片号，响应未知返回 None。持久桶始终兜底。"""
        keys = [self.prefix + charge.key for charge in charges]
        args = [
            value
            for charge in charges
            for value in (charge.rate / ApplicationLimits.RATE_PERIOD_SECONDS, charge.capacity)
        ]
        try:
            async with asyncio.timeout(self.timeout):
                turn = int(
                    await self.client.execute_command(
                        "EVAL", self.SCRIPT, len(keys), *keys, *args, shards
                    )
                )
        except (RedisError, RedisClusterException, TimeoutError, OSError):
            return None
        if not turn:
            raise DomainError("APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429)
        return turn - 1

    async def close(self) -> None:
        """随 API 进程释放连接。"""
        await self.client.aclose()


class ApplicationBudgetService:
    """全局桶受控幂等懒建；其余缺桶或数据库不可用失败关闭。"""

    SHARDS: Final = 10
    TOKEN_UNITS: Final = 10**12  # 与持久桶 DECIMAL(18, 12) 保持一致。

    MICROSECOND: Final = timedelta(microseconds=1)
    UNITS_PER_MICROSECOND: Final = TOKEN_UNITS // 1_000_000

    def __init__(self, database: Database, redis: RedisBudget | None = None) -> None:
        self.database, self.redis = database, redis

    @staticmethod
    async def check_capacity(
        session: AsyncSession, access: ApplicationAccessContext, run_id: int
    ) -> None:
        """READ COMMITTED 下锁后新语句读取所有已提交和本事务的事实。

        仅在提交前串行化最后一次计数，专用互斥行不参与令牌补充和扣减。
        不能使用 Redis 短租约代替事务锁，进程挂起或回滚也必须保持上限。
        """
        key = ApplicationLimits.ADMISSION_GATE
        await ensure_rows(session, ApplicationRateBucket.key, [{"key": key, "tokens": 0}])
        from agent_platform.modules.bots.models import Chat

        # 两个入口用同一提交门和总额度。只投影标识，不加载策略与会话正文。
        current = (Run.id != run_id, Run.status.not_in(TERMINAL_STATUSES))
        active = union_all(
            select(RunAccessContext.tenant_id, RunAccessContext.application_id)
            .join(Run, Run.id == RunAccessContext.run_id)
            .where(*current, RunAccessContext.deadline > func.utc_timestamp(6)),
            select(Chat.tenant_id, Chat.application_id)
            .join(Run, Run.id == Chat.last_run_id)
            .where(
                *current,
                Chat.application_id.is_not(None),
                Run.kind == "AGENT",
                Run.deadline > func.utc_timestamp(6),
            ),
        ).subquery()
        tenant = active.c.tenant_id == access.actor.tenant_id
        application = and_(tenant, active.c.application_id == access.application_id)
        counts = (await session.execute(
            select(
                func.count(),
                func.count(case((tenant, 1))),
                func.count(case((application, 1))),
            ).select_from(active)
        )).one()
        if (counts[0] >= ApplicationLimits.GLOBAL_CONCURRENT
                or counts[1] >= ApplicationLimits.TENANT_CONCURRENT
                or counts[2] >= access.budgets.max_concurrent):
            raise DomainError("APPLICATION_CONCURRENCY_LIMIT", "受理中运行已达到共享并发上限", 429)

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
        if not charges:
            return
        shard = None
        if not token and self.redis is not None:
            shard = await self.redis.reserve(charges, self.SHARDS)
        # 同槽轮转分散常态流量，断连后各副本仍扣同一份持久额度，避免切换扩容。
        if shard is None:
            shard = secrets.randbelow(self.SHARDS)
        ordered = sorted(charges, key=lambda item: item.key)
        if await self._debit(ordered, shard):
            return
        # 不持有原锁升级，避免两个热点分片互相等待。重新锁定后重算全部余额。
        if not await self._debit(ordered, None):
            raise DomainError("APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429)

    @classmethod
    def _choices(cls, charge: BucketCharge, shard: int | None) -> list[BucketCharge]:
        if shard is not None:
            return [cls._shard(charge, shard)]
        if cls._shard(charge, 0) == charge:
            return [charge]
        return [cls._shard(charge, index) for index in range(cls.SHARDS)]

    async def _debit(self, ordered: list[BucketCharge], shard: int | None) -> bool:
        """常态按主键锁每个维度的一行。余额不足返回 False，单桶超限直接拒绝。

        遇到缺失的固定桶，释放已有锁再幂等懒建，随后必须重新锁读。拒绝时各维度
        均无部分扣减。初始化和扣减均不跨越鉴权、冻结目标或创建运行。
        """
        groups = [self._choices(charge, shard) for charge in ordered]
        selected = [item for group in groups for item in group]
        lazy_keys = {
            item.key
            for original, group in zip(ordered, groups, strict=True)
            for item in group
            if item.key != original.key
            or item.key.startswith(f"{ApplicationLimits.GLOBAL_BUCKET_PREFIX}:")
        }
        statement = (
            select(ApplicationRateBucket)
            .where(ApplicationRateBucket.key.in_([item.key for item in selected]))
            .order_by(ApplicationRateBucket.key)
            .with_for_update()
        )
        for initialized in (False, True):
            async with self.database.sessions.begin() as session:
                rows = {row.key: row for row in await session.scalars(statement)}
                missing = [item for item in selected if item.key not in rows]
                if not missing:
                    now = await database_now(session)
                    changes: dict[str, float] = {}
                    for original, group in zip(ordered, groups, strict=True):
                        debit = self._take_one(group, rows, now)
                        if not debit:
                            if original == group[0]:
                                raise DomainError(
                                    "APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429
                                )
                            return False
                        changes.update(debit)
                    for key, balance in changes.items():
                        rows[key].tokens = balance
                        rows[key].updated_at = max(now, rows[key].updated_at)
                    return True
            if initialized or any(item.key not in lazy_keys for item in missing):
                break
            async with self.database.sessions.begin() as session:
                await ensure_rows(
                    session,
                    ApplicationRateBucket.key,
                    [
                        {
                            "key": item.key,
                            "tokens": item.capacity,
                            "updated_at": func.utc_timestamp(6),
                        }
                        for item in missing
                    ],
                )
        raise DomainError("BUDGET_UNAVAILABLE", "共享调用预算未初始化", 503)

    @classmethod
    def _take_one(
        cls, group: list[BucketCharge], rows: dict[str, ApplicationRateBucket], now: datetime
    ) -> dict[str, float]:
        """优先从最满的一片扣款。若只余碎片，按持久精度拼足一枚，未凑足则完全不写。"""
        # 用 DECIMAL 最小单位累积，不把多个不足一枚的余额向上舍入成可用令牌。
        balances: dict[str, int] = {}
        for item in group:
            row = rows[item.key]
            elapsed = max(0, (now - row.updated_at) // cls.MICROSECOND)
            refill = (
                elapsed
                * item.rate
                * cls.UNITS_PER_MICROSECOND
                // ApplicationLimits.RATE_PERIOD_SECONDS
            )
            units = round(row.tokens * cls.TOKEN_UNITS) + refill
            balances[item.key] = min(item.capacity * cls.TOKEN_UNITS, units)
        changes: dict[str, float] = {}
        remaining = cls.TOKEN_UNITS
        for key, units in sorted(balances.items(), key=lambda pair: pair[1], reverse=True):
            if units <= 0:
                continue
            changes[key] = max(0, units - remaining) / cls.TOKEN_UNITS
            remaining -= units
            if remaining <= 0:
                return changes
        return {}
