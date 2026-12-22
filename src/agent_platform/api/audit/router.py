"""审计查询 HTTP 适配；敏感正文投影由统一读取服务处理。"""

from fastapi import APIRouter

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.audit.reader import AuditQuery, AuditReader

router = APIRouter(prefix="/admin/riskcenter/audits", tags=["审计"])


@router.get("")
async def audits(
    actor: ActorDep,
    session: SessionDep,
    resource_id: str | None = None,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """返回授权审计；名单成员原文需要 DATA_READ，历史事实不改写。"""
    return await AuditReader(session).page(
        AuditQuery(resource_id=resource_id, limit=limit, offset=offset), actor
    )
