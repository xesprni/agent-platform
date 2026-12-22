"""受管理资源的HTTP适配；复用应用服务。"""
from fastapi import APIRouter

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.schemas import (
    AssetVersionQuery,
    CreateSkillCommand,
    UpdateSkillAssetCommand,
    UpdateSkillCommand,
)
from agent_platform.modules.policies.schemas import JsonObject

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 资产"])


@router.get("/skills")
async def skills(session: SessionDep, settings: SettingsDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 30, include_deleted: bool = False) -> JsonObject:
    return await AgentAssetService(session, settings).list(AssetKinds.SKILL, actor, offset, limit, include_deleted=include_deleted)



@router.post("/skills", status_code=201)
async def create_skill(command: CreateSkillCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentAssetService(session, settings).create_skill(command, actor)



@router.get("/skills/{asset_id}")
async def skill(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                metadata_only: bool = False) -> JsonObject:
    """默认返回正文；轻量模式用于离页绑定名称和启停状态解析。"""
    service = AgentAssetService(session, settings)
    if metadata_only:
        return await service.metadata(asset_id, AssetKinds.SKILL, actor)
    return await service.describe(await service.get(asset_id, AssetKinds.SKILL, actor))



@router.post("/skills/{asset_id}/revisions")
async def revise_skill(asset_id: str, command: UpdateSkillCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentAssetService(session, settings).update_skill(asset_id, command, actor)



@router.get("/skills/{asset_id}/versions")
async def skill_versions(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentAssetService(session, settings).versions(asset_id, AssetKinds.SKILL, actor)



@router.patch("/skills/{asset_id}")
async def update_skill_asset(asset_id: str, command: UpdateSkillAssetCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """统一修改 Skill 内容/元数据/启停；原 revisions 接口继续可用。"""
    return await AgentAssetService(session, settings).update_skill_asset(asset_id, command, actor)



@router.get("/skills/{asset_id}/version-options")
async def skills_version_options(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                                 offset: Offset = 0, limit: Limit = 30) -> JsonObject:
    """分页版本元数据；正文使用明确修订的详情端点。"""
    return await AgentAssetService(session, settings).version_options(asset_id, AssetKinds.SKILL,
        AssetVersionQuery(offset=offset, limit=limit), actor)



@router.get("/skills/{asset_id}/versions/{revision}")
async def skills_version_detail(asset_id: str, revision: int, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """读取固定历史正文，不回退 latest。"""
    return await AgentAssetService(session, settings).version_detail(asset_id, AssetKinds.SKILL, revision, actor)



@router.delete("/skills/{asset_id}")
async def delete_asset(asset_id: str, command: DeleteAssetCommand, session: SessionDep,
                       settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """软删除目录资源并撤销后续调用，保留修订与固定历史。"""
    return await AgentAssetService(session, settings).delete(asset_id, AssetKinds.SKILL, command, actor)
