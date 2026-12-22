"""审计写入端口，与调用用例共用一个事务。"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.request_context import request_trace_id


@dataclass(frozen=True, kw_only=True)
class AuditEvent:
    """已脱敏业务事件，payload 不允许传递外部异常或秘密配置。"""

    action: str
    resource_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    application_id: str | None = None


def record_audit(session: AsyncSession, actor: Actor, event: AuditEvent) -> None:
    """暂存审计，由调用方原子提交或回滚。"""
    session.add(
        AuditRecord(
            tenant_id=actor.tenant_id,
            actor_id=actor.internal_id,
            category="security" if event.action.startswith("security.") else "business",
            action=event.action,
            resource_id=event.resource_id,
            payload=event.payload,
            application_id=event.application_id,
            trace_id=request_trace_id.get(),
        )
    )
