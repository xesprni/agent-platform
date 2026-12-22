"""受管理资源的HTTP适配；复用应用服务。"""
from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    SessionDep,
    SettingsDep,
)
from agent_platform.modules.agents.resources import AgentResourceService
from agent_platform.modules.agents.schemas import (
    DatabaseResourcePage,
    DatabaseResourceQuery,
    DorisResourceQuery,
)
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import DorisGrantCommand
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/admin/riskcenter", tags=["Agent 资产"])


@router.put("/connections/{connection_id}/doris-grants")
async def grant_doris(connection_id: str, command: DorisGrantCommand, database: DatabaseDep, settings: SettingsDep, actor: ActorDep) -> dict[str, object]:
    return await DorisAuthorizer(database, settings).grant(connection_id, command, actor)



@router.get("/agent-tools")
async def builtin_tools(actor: ActorDep) -> JsonObject:
    """平台已实现工具目录及当前权限提示；不执行工具。"""
    return BuiltinToolRegistry.catalog(actor)



@router.get("/agent-resources/doris")
async def doris_resources(session: SessionDep, actor: ActorDep,
                          offset: Offset = 0, limit: Limit = 30,
                          connection_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
                          revision: Annotated[int | None, Query(ge=1)] = None) -> JsonObject:
    """只读取已登记授权，不连接 Doris，不输出地址或密钥。"""
    if revision is not None and connection_id is None:
        raise DomainError("INVALID_RESOURCE_QUERY", "历史修订必须指定连接")
    return await AgentResourceService(session).doris(DorisResourceQuery(offset=offset, limit=limit,
        connection_id=connection_id, revision=revision), actor)



@router.get("/agent-resources/database")
async def database_resources(
    session: SessionDep,
    actor: ActorDep,
    offset: Offset = 0,
    limit: Limit = 30,
    connection_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    revision: Annotated[int | None, Query(ge=1)] = None,
) -> DatabaseResourcePage:
    """列出账号执行可选连接；不要求旧 Doris Grant，也不向外部源发送探测。"""
    if revision is not None and connection_id is None:
        raise DomainError("INVALID_RESOURCE_QUERY", "历史修订必须指定连接")
    return await AgentResourceService(session).database(
        DatabaseResourceQuery(
            offset=offset, limit=limit, connection_id=connection_id, revision=revision
        ),
        actor,
    )

