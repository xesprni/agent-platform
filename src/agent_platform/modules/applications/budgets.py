"""ORM持久令牌桶与接受并发；全实例共享，不等待外部I/O且无永久占用。"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert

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


class ApplicationBudgetService:
    """全局桶受控幂等懒建；其余缺桶或数据库不可用失败关闭。"""

    def __init__(self, database: Database) -> None:
        self.database = database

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
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            for charge in sorted(charges, key=lambda item: item.key):
                if charge.key.startswith(f"{ApplicationLimits.GLOBAL_BUCKET_PREFIX}:"):
                    await session.execute(
                        mysql_insert(ApplicationRateBucket)
                        .values(key=charge.key, tokens=charge.capacity, updated_at=now)
                        .on_duplicate_key_update(key=ApplicationRateBucket.key)
                    )
                row = await session.scalar(
                    select(ApplicationRateBucket)
                    .where(ApplicationRateBucket.key == charge.key)
                    .with_for_update()
                )
                if row is None:
                    raise DomainError("BUDGET_UNAVAILABLE", "共享调用预算未初始化", 503)
                elapsed = max(0, (now - row.updated_at).total_seconds())
                available = min(
                    float(charge.capacity),
                    row.tokens + elapsed * charge.rate / ApplicationLimits.RATE_PERIOD_SECONDS,
                )
                if available < 1:
                    raise DomainError("APPLICATION_RATE_LIMITED", "调用频率超过共享预算", 429)
                row.tokens = available - 1
                row.updated_at = now
