"""受管理资源的HTTP适配；复用应用服务。"""
from typing import Annotated

from fastapi import APIRouter, Query, Request

from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient
from agent_platform.adapters.agent_runtime.mcp import MCPDeadline, MCPRemoteClient
from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.grafana_mcp import GrafanaConnectionInfo, MCPDiscoveryResult
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.schemas import (
    AssetVersionQuery,
    MCPConnectionCommand,
    ModelCatalogQuery,
    UpdateMCPConnectionCommand,
)
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JSON_OBJECT_LIST_ADAPTER

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 资产"])


@router.get("/mcp-connections")
async def mcps(session: SessionDep, settings: SettingsDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 30, include_deleted: bool = False) -> JsonObject:
    """部署默认项单独展示，不作为可编辑资产参与分页或绑定。"""
    page = await AgentAssetService(session, settings).list(
        AssetKinds.MCP, actor, offset, limit, include_deleted=include_deleted
    )
    return {**page, "default_mcp": settings.default_mcp_name}


@router.post("/mcp-connections", status_code=201)
async def create_mcp(command: MCPConnectionCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    return await AgentAssetService(session, settings).create_mcp(command, actor)



# 固定路由先于资产 ID 匹配。默认连接未配置时不得回落到租户的同名资产。
@router.get("/mcp-connections/default")
async def default_mcp_detail(request: Request, actor: ActorDep) -> GrafanaConnectionInfo:
    """仅展示非秘密配置及本地授权清单，不触发握手。"""
    actor.require(Permission.READ)
    client: GrafanaMCPClient = request.app.state.runtime.grafana_mcp
    return client.describe()


@router.post("/mcp-connections/default/test")
async def test_default_mcp(
    request: Request, session: SessionDep, actor: ActorDep
) -> MCPDiscoveryResult:
    """只发现可用工具。复用进程连接池，网络等待期间释放鉴权事务。"""
    actor.require(Permission.READ)
    actor.require(Permission.CONNECTION_MANAGE)
    actor.require(Permission.DATA_READ)
    await session.rollback()
    client: GrafanaMCPClient = request.app.state.runtime.grafana_mcp
    return await client.discover()


@router.post("/mcp-connections/{asset_id}/test")
async def test_mcp(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    actor.require(Permission.CONNECTION_MANAGE)
    service = AgentAssetService(session, settings)
    asset = await service.get(asset_id, AssetKinds.MCP, actor)
    config = (await service.revision(asset)).config
    credential = await service.credential(asset_id, AssetKinds.MCP, actor)
    await session.rollback()
    result = await MCPRemoteClient(config, credential,
        deadline=MCPDeadline.after(settings.agent_mcp_timeout_max_seconds),
        allowed_hosts=settings.outbound_host_allowlist).list_tools()
    result["tools"] = JSON_OBJECT_ADAPTER.validate_python({"tools": [
        {**item, "wire_name": MCPRemoteClient.wire_name(asset_id, str(item["name"]))}
        for item in JSON_OBJECT_LIST_ADAPTER.validate_python(result["tools"])]})["tools"]
    return result



@router.get("/mcp-connections/{asset_id}")
async def mcp_detail(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                     metadata_only: bool = False) -> JsonObject:
    """返回非秘密配置供详情页检查。"""
    service = AgentAssetService(session, settings)
    if metadata_only:
        return await service.metadata(asset_id, AssetKinds.MCP, actor)
    return await service.describe(await service.get(asset_id, AssetKinds.MCP, actor))



@router.patch("/mcp-connections/{asset_id}")
async def update_mcp(asset_id: str, command: UpdateMCPConnectionCommand, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """更新 MCP 白名单、端点、启停或可选密钥。"""
    return await AgentAssetService(session, settings).update_mcp(asset_id, command, actor)



@router.get("/mcp-connections/{asset_id}/versions")
async def mcp_versions(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """展示远端连接历史版本，恢复仍按 run 冻结目录执行。"""
    return await AgentAssetService(session, settings).versions(asset_id, AssetKinds.MCP, actor)



@router.get("/mcp-connections/{asset_id}/catalog")
async def mcp_catalog(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                      revision: Annotated[int | None, Query(ge=1)] = None,
                      offset: Offset = 0, limit: Limit = 30) -> JsonObject:
    """列出固定修订登记白名单；Schema 仍须运行时发现核验。"""
    return await AgentAssetService(session, settings).mcp_catalog(asset_id,
        ModelCatalogQuery(revision=revision, offset=offset, limit=limit), actor)



@router.get("/mcp-connections/{asset_id}/version-options")
async def mcp_connections_version_options(asset_id: str, session: SessionDep, settings: SettingsDep, actor: ActorDep,
                                 offset: Offset = 0, limit: Limit = 30) -> JsonObject:
    """分页版本元数据；正文使用明确修订的详情端点。"""
    return await AgentAssetService(session, settings).version_options(asset_id, AssetKinds.MCP,
        AssetVersionQuery(offset=offset, limit=limit), actor)



@router.get("/mcp-connections/{asset_id}/versions/{revision}")
async def mcp_connections_version_detail(asset_id: str, revision: int, session: SessionDep, settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """读取固定历史正文，不回退 latest。"""
    return await AgentAssetService(session, settings).version_detail(asset_id, AssetKinds.MCP, revision, actor)



@router.delete("/mcp-connections/{asset_id}")
async def delete_asset(asset_id: str, command: DeleteAssetCommand, session: SessionDep,
                       settings: SettingsDep, actor: ActorDep) -> JsonObject:
    """软删除目录资源并撤销后续调用，保留修订与固定历史。"""
    return await AgentAssetService(session, settings).delete(asset_id, AssetKinds.MCP, command, actor)
