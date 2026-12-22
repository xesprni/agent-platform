"""目标日志的租户范围只读投影；分页前关联操作人，不逐条查账号。"""

from sqlalchemy import func, select

from agent_platform.bootstrap.database import Database
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.deliveries.destination_schemas import (
    DestinationHistoryEntry,
    DestinationHistoryPage,
    DestinationHistoryQuery,
)
from agent_platform.modules.deliveries.destinations import DeliveryDestinationService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission


class DestinationHistoryReader:
    """返回目标实际操作记录，缺失账号保留日志并以空名称表达历史身份。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def list(self, query: DestinationHistoryQuery, actor: Actor) -> DestinationHistoryPage:
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            target = await DeliveryDestinationService.row(session, query.identifier, actor)
            conditions = [
                AuditRecord.tenant_id == actor.tenant_id,
                AuditRecord.resource_id == target.uid,
                AuditRecord.action.startswith("delivery.destination."),
            ]
            rows = (
                await session.execute(
                    select(AuditRecord, Identity.username)
                    .outerjoin(
                        Identity,
                        (Identity.id == AuditRecord.actor_id)
                        & (Identity.tenant_id == AuditRecord.tenant_id),
                    )
                    .where(*conditions)
                    .order_by(AuditRecord.created_at.desc(), AuditRecord.id.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(AuditRecord).where(*conditions)
            )
            return DestinationHistoryPage(
                items=[
                    DestinationHistoryEntry(
                        id=record.uid,
                        actor=username,
                        action=record.action,
                        created_at=record.created_at,
                        payload=record.payload,
                    )
                    for record, username in rows
                ],
                total=total or 0,
            )
