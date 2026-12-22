"""Agent 八页签配置 API，保存、发布和回退都经版本服务。"""
from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.modules.agents.config_diff import AgentDiffService
from agent_platform.modules.agents.management import AgentManagementService
from agent_platform.modules.agents.management_schemas import (
    AgentDiffQuery,
    AgentRunHistoryQuery,
    CopyAgentCommand,
    DeleteAgentCommand,
    SetAgentEnabledCommand,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.prompt_preview import PromptPreviewService
from agent_platform.modules.agents.runtime_preview import AgentRuntimePreviewService
from agent_platform.modules.agents.schemas import (
    AgentListQuery,
    AgentVersionQuery,
    CreateAgentCommand,
    PromptPreviewCommand,
    RevisionCommand,
    RollbackAgentCommand,
    RuntimePreviewCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.usage import AgentUsageService
from agent_platform.modules.agents.usage_contracts import AgentRunHistoryPage
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import RunStatus

router = APIRouter(prefix="/admin/riskcenter/agents", tags=["Agent 配置"])


@router.post("/{profile_id}/prompt-preview")
async def preview(profile_id: str, command: PromptPreviewCommand, database: DatabaseDep, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await PromptPreviewService(session, settings, database).preview(profile_id, command, actor)


@router.get("")
async def profiles(session: SessionDep, settings: SettingsDep, actor: ActorDep,
                   offset: Offset = 0, limit: Limit = 30,
                   policy_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
                   profile_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
                   include_deleted: bool = False) -> JsonObject:
    """可选策略协作目录；精确恢复选择仍复用生效授权过滤及计数。"""
    return await AgentProfileService(session, settings).list(actor, AgentListQuery(offset=offset, limit=limit, policy_id=policy_id, profile_id=profile_id, include_deleted=include_deleted))


@router.post("", status_code=201)
async def create(command: CreateAgentCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentProfileService(session, settings).create(command, actor)


@router.get("/{profile_id}")
async def detail(profile_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    service = AgentProfileService(session, settings)
    return await service.describe(await service.get(profile_id, actor))


@router.delete("/{profile_id}")
async def delete(profile_id: str, command: DeleteAgentCommand, session: SessionDep,
                 settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """软删除Profile；不会提前释放运行writer或删除聊天历史。"""
    return await AgentManagementService(session, settings).delete(profile_id, command, actor)


@router.patch("/{profile_id}")
async def update(profile_id: str, command: UpdateAgentCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentProfileService(session, settings).update(profile_id, command, actor)


@router.post("/{profile_id}/publish")
async def publish(profile_id: str, command: RevisionCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentProfileService(session, settings).publish(profile_id, command.expected_revision, actor)


@router.post("/{profile_id}/rollback")
async def rollback(profile_id: str, command: RollbackAgentCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentProfileService(session, settings).rollback(profile_id, command.revision, actor)


@router.get("/{profile_id}/versions")
async def versions(profile_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                   offset: Offset = 0, limit: Limit = 30,
                   published: bool | None = None) -> JsonObject:
    return await AgentProfileService(session, settings).versions(profile_id, actor,
        AgentVersionQuery(offset=offset, limit=limit, published=published))


@router.get("/{profile_id}/versions/{revision}")
async def version(profile_id: str, revision: int, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentProfileService(session, settings).version(profile_id, revision, actor)


@router.post("/{profile_id}/runtime-preview")
async def runtime_preview(profile_id: str, command: RuntimePreviewCommand, session: SessionDep,
                           settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """仅预览 v4 的目录、命名空间和中断解释，不执行外部请求。"""
    return await AgentRuntimePreviewService(session, settings).preview(profile_id, command, actor)


@router.post("/{profile_id}/copies", status_code=201)
async def copy_profile(profile_id: str, command: CopyAgentCommand, session: SessionDep,
                       settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """复制明确固定修订；新资源默认私有、停用、未发布。"""
    return await AgentManagementService(session, settings).copy(profile_id, command, actor)


@router.post("/{profile_id}/enabled")
async def set_enabled(profile_id: str, command: SetAgentEnabledCommand, session: SessionDep,
                      settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """启停与编辑共用CAS，生效版本指针不改变。"""
    return await AgentManagementService(session, settings).set_enabled(profile_id, command, actor)


@router.get("/{profile_id}/diff")
async def config_diff(profile_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                      from_revision: Annotated[int, Query(ge=1)],
                      to_revision: Annotated[int, Query(ge=1)]) -> JsonObject:
    """有界结构比较，不伪造未保存在版本中的元数据历史。"""
    return await AgentDiffService(session, settings).diff(profile_id,
        AgentDiffQuery(from_revision=from_revision, to_revision=to_revision), actor)


@router.get("/{profile_id}/runs")
async def profile_runs(profile_id: str, session: SessionDep, actor: ActorDep,
                       offset: Offset = 0,
                       limit: Limit = 30,
                       status: RunStatus | None = None,
                       profile_revision: Annotated[int | None, Query(ge=1)] = None) -> AgentRunHistoryPage:
    """本人运行元数据和真实用量摘要；不返回聊天正文。"""
    return await AgentUsageService(session).history(profile_id,
        AgentRunHistoryQuery(offset=offset, limit=limit, status=status, profile_revision=profile_revision), actor)
