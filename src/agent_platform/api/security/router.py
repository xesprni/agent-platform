"""安全策略及安全审计HTTP适配，读取权限独立于普通业务查看。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.api.security.schemas import SecurityEventFilters
from agent_platform.modules.audit.security import (
    SecurityEventPage,
    SecurityEventReader,
)
from agent_platform.modules.identity.access_schemas import SecurityPolicyView, UpdateSecurityPolicy
from agent_platform.modules.identity.access_service import SecurityPolicyService
from agent_platform.modules.identity.schemas import Permission

router = APIRouter(prefix="/admin/riskcenter/security", tags=["安全"])


@router.get("/policy", response_model=SecurityPolicyView)
async def policy(session: SessionDep, settings: SettingsDep, actor: ActorDep) -> SecurityPolicyView:
    """读取安全策略，不因读取隐式创建策略行。"""
    actor.require(Permission.SECURITY_READ)
    return await SecurityPolicyService(session, settings).current(actor.tenant_id)


@router.put("/policy", response_model=SecurityPolicyView)
async def update_policy(
    command: UpdateSecurityPolicy, session: SessionDep, settings: SettingsDep, actor: ActorDep
) -> SecurityPolicyView:
    """近期人工验证后更新策略并写入原因。"""
    return await SecurityPolicyService(session, settings).update(command, actor)


@router.get("/events", response_model=SecurityEventPage)
async def events(
    query: Annotated[SecurityEventFilters, Query()],
    session: SessionDep,
    actor: ActorDep,
) -> SecurityEventPage:
    """保留匿名事件的脱敏投影；普通read没有此读取能力。"""
    return await SecurityEventReader(session).page(query.to_query(), actor)
