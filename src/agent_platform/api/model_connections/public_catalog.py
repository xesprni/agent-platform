"""只读查询网关公开的对话模型，可用于创建连接时选择模型 ID。"""

from fastapi import APIRouter, Request

from agent_platform.adapters.openrouter_catalog import OpenRouterCatalog, PublicModelDirectory
from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.identity.schemas import Permission

router = APIRouter(prefix="/admin/riskcenter/model-providers", tags=["Agent 资产"])


@router.get("/openrouter/models")
async def openrouter_models(request: Request, actor: ActorDep, session: SessionDep) -> PublicModelDirectory:
    actor.require(Permission.CONNECTION_MANAGE)
    await session.rollback()
    catalog: OpenRouterCatalog = request.app.state.openrouter_catalog
    return await catalog.read()
