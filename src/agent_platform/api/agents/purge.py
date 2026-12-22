"""独立会话清理 API；冻结后由控制 Worker 分批清理 SDK 与展示状态。"""
from fastapi import APIRouter

from agent_platform.api.dependencies import ActorDep, DatabaseDep
from agent_platform.modules.agents.purge import AgentThreadPurgeService, PurgeThreadCommand
from agent_platform.modules.policies.schemas import JsonObject

router = APIRouter(prefix="/admin/riskcenter/agent-threads", tags=["Agent 会话清理"])


@router.post("/{thread_id}/purge", status_code=202)
async def request_purge(thread_id: str, command: PurgeThreadCommand, database: DatabaseDep, actor: ActorDep) -> JsonObject:
    """需要明确确认和原因；返回接受状态不代表 SDK 清理已经完成。"""
    return await AgentThreadPurgeService(database).request(thread_id, command, actor)


@router.get("/{thread_id}/purge")
async def purge_status(thread_id: str, database: DatabaseDep, actor: ActorDep) -> JsonObject:
    """轮询持久进度；失败由后台继续重试，业务审计始终保留。"""
    return await AgentThreadPurgeService(database).status(thread_id, actor)
