"""受管理资源的HTTP适配；复用应用服务。"""
from typing import Annotated

from fastapi import APIRouter, Query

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
    ModelCatalogQuery,
    ModelConnectionCommand,
    ModelProbeCommand,
    UpdateModelConnectionCommand,
)
from agent_platform.modules.policies.schemas import JsonObject

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 资产"])


@router.get("/model-connections/{asset_id}/catalog")
async def model_catalog(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                        revision: Annotated[int | None, Query(ge=1)] = None,
                        offset: Offset = 0, limit: Limit = 30) -> JsonObject:
    """投影已登记的模型能力；不解密凭据、不调用供应商发现接口。"""
    return await AgentAssetService(session, settings).model_catalog(asset_id,
        ModelCatalogQuery(revision=revision, offset=offset, limit=limit), actor)



@router.get("/model-connections")
async def models(session: SessionDep, settings: SettingsDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 30, include_deleted: bool = False, include_cli: bool = False) -> JsonObject:
    """只有 Agent 模型选择器显式请求 CLI，旧目录和 Workflow 保留 HTTP 协议。"""
    kinds = AssetKinds.AGENT_MODELS if include_cli else AssetKinds.MODEL
    return await AgentAssetService(session, settings).list(kinds, actor, offset, limit, include_deleted=include_deleted)



@router.post("/model-connections", status_code=201)
async def create_model(command: ModelConnectionCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentAssetService(session, settings).create_model(command, actor)



@router.get("/model-connections/{asset_id}")
async def model(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                metadata_only: bool = False) -> JsonObject:
    """完整详情限 HTTP 模型。metadata_only 同时可解析 CLI 标签，绝不加载绑定或凭据。"""
    service = AgentAssetService(session, settings)
    if metadata_only:
        return await service.metadata(asset_id, AssetKinds.AGENT_MODELS, actor)
    return await service.describe(await service.get(asset_id, AssetKinds.MODEL, actor))



@router.post("/model-connections/{asset_id}/test")
async def test_model(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                     command: ModelProbeCommand | None = None) -> JsonObject:
    """指定模型时执行一次短对话；旧调用可继续探测模型目录。"""
    return await AgentAssetService(session, settings).test_model(asset_id, actor, model_id=command.model_id if command else None)



@router.patch("/model-connections/{asset_id}")
async def update_model(asset_id: str, command: UpdateModelConnectionCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """CAS 保存模型配置、启停或密钥轮换，不返回任何凭据。"""
    return await AgentAssetService(session, settings).update_model(asset_id, command, actor)



@router.get("/model-connections/{asset_id}/versions")
async def model_versions(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """展示不可变历史配置，不包含历史秘密。"""
    return await AgentAssetService(session, settings).versions(asset_id, AssetKinds.MODEL, actor)



@router.get("/model-connections/{asset_id}/version-options")
async def model_connections_version_options(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                                 offset: Offset = 0, limit: Limit = 30) -> JsonObject:
    """分页版本元数据；正文使用明确修订的详情端点。"""
    return await AgentAssetService(session, settings).version_options(asset_id, AssetKinds.MODEL,
        AssetVersionQuery(offset=offset, limit=limit), actor)



@router.get("/model-connections/{asset_id}/versions/{revision}")
async def model_connections_version_detail(asset_id: str, revision: int, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """读取固定历史正文，不回退 latest。"""
    return await AgentAssetService(session, settings).version_detail(asset_id, AssetKinds.MODEL, revision, actor)



@router.delete("/model-connections/{asset_id}")
async def delete_asset(asset_id: str, command: DeleteAssetCommand, session: SessionDep,
                       settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """软删除目录资源并撤销后续调用，保留修订与固定历史。"""
    return await AgentAssetService(session, settings).delete(asset_id, AssetKinds.MODEL, command, actor)
