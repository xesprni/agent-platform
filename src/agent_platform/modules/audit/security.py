"""脱敏安全事件的窄写入与独立权限读取；匿名事件绝不借用管理员。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, JsonValue
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.constants import SecurityDefaults
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class SecurityEventCommand:
    """只接收可公开安全元数据；凭据、验证码和异常原文没有输入字段。"""

    tenant_id: str
    action: str
    resource_id: str
    outcome: Literal["success", "failure", "rejected"] = "success"
    actor: Actor | None = None
    trace_id: str | None = None
    error_code: str | None = None
    application_id: str | None = None


def record_security_event(session: AsyncSession, command: SecurityEventCommand) -> None:
    """加入调用者事务，匿名tenant仅允许由服务端部署/查得身份提供。"""
    if command.actor is not None and command.actor.tenant_id != command.tenant_id:
        raise DomainError("SECURITY_EVENT_TENANT_MISMATCH", "事件身份不属于当前租户", 403)
    session.add(
        AuditRecord(
            tenant_id=command.tenant_id,
            actor_id=command.actor.internal_id if command.actor else None,
            action=command.action,
            resource_id=command.resource_id,
            category="security",
            outcome=command.outcome,
            trace_id=command.trace_id,
            application_id=command.application_id,
            payload={"error_code": command.error_code} if command.error_code else {},
        )
    )


class SecurityEventView(BaseModel):
    """安全事件公开投影，不包含密码或原始认证输入。"""

    id: str
    actor_id: str | None
    actor_name: str | None
    application_id: str | None
    action: str
    resource_id: str
    outcome: str
    created_at: datetime
    trace_id: str | None
    payload: dict[str, JsonValue]


class SecurityEventPage(BaseModel):
    """安全审计的有界分页。"""

    items: list[SecurityEventView]
    total: int


@dataclass(frozen=True, kw_only=True)
class SecurityEventQuery:
    """同租户分页筛选，不接受任意payload搜索。"""

    limit: int = SecurityDefaults.PAGE_SIZE
    offset: int = 0
    action: str | None = None
    outcome: str | None = None
    actor_id: str | None = None
    application_id: str | None = None
    trace_id: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None


class SecurityEventReader:
    """普通业务read与安全审计权限分离。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def page(self, query: SecurityEventQuery, actor: Actor) -> SecurityEventPage:
        """外连接保留匿名事件；items和total使用同一租户/类别谓词。"""
        actor.require(Permission.SECURITY_AUDIT_READ)
        if (
            not 1 <= query.limit <= SecurityDefaults.MAX_PAGE_SIZE
            or not 0 <= query.offset <= SecurityDefaults.MAX_OFFSET
        ):
            raise DomainError("INVALID_PAGE", "分页参数超出范围", 422)
        conditions = [AuditRecord.tenant_id == actor.tenant_id, AuditRecord.category == "security"]
        if query.action:
            conditions.append(AuditRecord.action == query.action)
        if query.outcome:
            conditions.append(AuditRecord.outcome == query.outcome)
        if query.actor_id is not None:
            conditions.append(
                AuditRecord.actor_id.in_(
                    select(Identity.id).where(
                        Identity.uid == parse_public_uid(query.actor_id),
                        Identity.tenant_id == actor.tenant_id,
                    )
                )
            )
        if query.application_id is not None:
            application_id = parse_public_uid(query.application_id)
            if application_id is None:
                raise DomainError("INVALID_FILTER", "应用筛选标识格式无效", 422)
            conditions.append(AuditRecord.application_id == application_id)
        if query.trace_id is not None:
            conditions.append(AuditRecord.trace_id == query.trace_id)
        for timestamp in (query.created_from, query.created_to):
            if timestamp is not None and (
                timestamp.tzinfo is None or timestamp.utcoffset() is None
            ):
                raise DomainError("INVALID_TIME_RANGE", "时间筛选必须包含时区", 422)
        if query.created_from and query.created_to and query.created_from > query.created_to:
            raise DomainError("INVALID_TIME_RANGE", "起始时间不能晚于结束时间", 422)
        if query.created_from is not None:
            conditions.append(AuditRecord.created_at >= aware(query.created_from).replace(tzinfo=None))
        if query.created_to is not None:
            conditions.append(AuditRecord.created_at <= aware(query.created_to).replace(tzinfo=None))
        rows = (
            await self.session.execute(
                select(AuditRecord, Identity.uid, Identity.username)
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
        items = [
            SecurityEventView(
                id=record.uid,
                actor_id=uid,
                actor_name=username,
                application_id=record.application_id,
                action=record.action,
                resource_id=record.resource_id,
                outcome=record.outcome,
                created_at=aware(record.created_at),
                trace_id=record.trace_id,
                payload=record.payload,
            )
            for record, uid, username in rows
        ]
        return SecurityEventPage(items=items, total=total or 0)
