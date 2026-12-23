"""审计读取投影；名单成员原文受 DATA_READ 控制，持久事实保持原样。"""

from dataclasses import dataclass
from typing import Final

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class AuditReadPolicy:
    """敏感事件族与读取预算；名单成员前后正文不能由通用 READ 绕过。"""

    LIST_ENTRY_PREFIX: Final = "list.entry."
    DEFAULT_LIMIT: Final = 30
    MAX_LIMIT: Final = 100


@dataclass(frozen=True, kw_only=True)
class AuditQuery:
    """同租户资源审计的有界查询参数。"""

    resource_id: str | None = None
    limit: int = AuditReadPolicy.DEFAULT_LIMIT
    offset: int = 0


class AuditReader:
    """数据库投影阶段就隐藏无权读取的名单原文，不修改历史 JSON。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def page(self, query: AuditQuery, actor: Actor) -> dict[str, object]:
        """READ 可看事件元数据；DATA_READ 才可看成员前后值。"""
        actor.require(Permission.READ)
        if not 1 <= query.limit <= AuditReadPolicy.MAX_LIMIT or query.offset < 0:
            raise DomainError("INVALID_PAGE", "审计分页参数超出范围", 422)
        conditions = [AuditRecord.tenant_id == actor.tenant_id, AuditRecord.category == "business"]
        if query.resource_id:
            conditions.append(AuditRecord.resource_id == query.resource_id)
        payload = (
            AuditRecord.payload
            if Permission.DATA_READ in actor.permissions
            else case(
                (AuditRecord.action.startswith(AuditReadPolicy.LIST_ENTRY_PREFIX), None),
                else_=AuditRecord.payload,
            )
        )
        rows = (
            await self.session.execute(
                select(
                    AuditRecord.uid.label("id"),
                    Identity.uid.label("actor_id"),
                    AuditRecord.action,
                    AuditRecord.resource_id,
                    payload.label("visible_payload"),
                    AuditRecord.created_at,
                )
                .outerjoin(Identity, Identity.id == AuditRecord.actor_id)
                .where(*conditions)
                .order_by(AuditRecord.created_at.desc(), AuditRecord.id.desc())
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count()).select_from(AuditRecord).where(*conditions)
        )
        items: list[dict[str, object]] = []
        for row in rows:
            visible = (
                {"redacted": True}
                if row.action.startswith(AuditReadPolicy.LIST_ENTRY_PREFIX)
                and Permission.DATA_READ not in actor.permissions
                else JSON_OBJECT_ADAPTER.validate_python(row.visible_payload)
            )
            items.append(
                {
                    "id": row.id,
                    "actor_id": row.actor_id,
                    "action": row.action,
                    "resource_id": row.resource_id,
                    "payload": visible,
                    "created_at": aware(row.created_at),
                }
            )
        return {"items": items, "total": total or 0}
