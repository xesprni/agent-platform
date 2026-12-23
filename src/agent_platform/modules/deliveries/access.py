"""已持久化投递意图的连接租约授权，不授予重新执行或读取来源的能力。"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.deliveries.models import DeliveryStatus, ResultDelivery
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.shared.contracts import DomainError, ExecutionContext


@dataclass(frozen=True, kw_only=True)
class DeliveryLeaseContext(ExecutionContext):
    """只能由持久任务领取器从 SENDING 行构造；令牌以数据库中的当前值为准。"""

    delivery_id: str


class DeliveryLeaseGuard:
    """复核领取身份、租户、终态运行、租约和冻结连接，避免把发送租约当成通用数据库权限。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def check(self, context: DeliveryLeaseContext, connection: ConnectionSnapshot) -> None:
        """只投影已领取行的目标与期限，令牌轮换或连接替换后拒绝借用。"""
        async with self.database.sessions() as session:
            await self.check_in_session(session, context, connection)

    @staticmethod
    async def check_in_session(
        session: AsyncSession, context: DeliveryLeaseContext, connection: ConnectionSnapshot
    ) -> None:
        """复用凭据解析的短事务，仍逐次核对授权。"""
        row = (
            await session.execute(
                select(ResultDelivery.target, ResultDelivery.lease_until)
                .join(Run, Run.id == ResultDelivery.run_id)
                .join(Identity, Identity.id == ResultDelivery.actor_id)
                .where(
                    ResultDelivery.uid == parse_public_uid(context.delivery_id),
                    ResultDelivery.tenant_id == context.tenant_id,
                    ResultDelivery.status == DeliveryStatus.SENDING,
                    ResultDelivery.token == context.attempt_token,
                    ResultDelivery.lease_until > func.utc_timestamp(6),
                    Run.uid == parse_public_uid(context.run_id),
                    Run.tenant_id == context.tenant_id,
                    Run.status.in_(TERMINAL_STATUSES),
                    Run.actor_id == ResultDelivery.actor_id,
                    Identity.tenant_id == context.tenant_id,
                    Identity.uid == parse_public_uid(context.actor_id),
                )
            )
        ).one_or_none()
        if (
            context.workload != "result.delivery"
            or row is None
            or not context.deadline
            or aware(row.lease_until) != aware(context.deadline)
            or not row.target.get("connection")
            or row.target.get("blocked")
            or ConnectionSnapshot.model_validate(row.target["connection"]) != connection
        ):
            raise DomainError("DELIVERY_LEASE_INVALID", "投递租约已失效或连接与固定目标不一致", 403)
