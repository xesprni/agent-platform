"""已认证的模型厂商目录与当前租户连接统计。"""

from fastapi import APIRouter

from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.agents.model_providers import ModelProviderList, list_model_providers

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 资产"])


@router.get("/model-providers")
async def model_providers(session: SessionDep, actor: ActorDep) -> ModelProviderList:
    """列出已核对的接入模板和实际登记数量。"""
    return await list_model_providers(session, actor)
