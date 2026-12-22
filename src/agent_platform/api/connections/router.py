"""连接登记、版本、测试与停用入口；公开响应排除凭据。"""

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.modules.connections.inspection import (
    ConnectionInspectionQuery,
    ConnectionInspectionService,
    ConnectionProbeResult,
)
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    DeleteConnectionCommand,
    ReviseConnectionCommand,
    RotateCredentialCommand,
    TestConnectionDraftCommand,
)
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Permission

router = APIRouter(prefix="/admin/riskcenter/connections", tags=["数据连接"])


class ConnectionStateCommand(BaseModel):
    """停用会阻止后续池借用，已运行 I/O 尽力排空。"""

    enabled: bool


@router.get("")
async def list_connections(
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    limit: Limit = 30,
    offset: Offset = 0,
    include_deleted: bool = False,
    category: Literal["database", "http"] | None = None,
) -> dict[str, object]:
    """有界分页；明文凭据与密文均不返回。"""
    return await ConnectionService(session, settings).list(
        actor, limit=limit, offset=offset, include_deleted=include_deleted, category=category
    )


@router.post("", status_code=201)
async def create(
    command: CreateConnectionCommand, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> dict[str, Any]:
    """创建配置和独立秘密。"""
    return await ConnectionService(session, settings).create(command, actor)


@router.post("/test", response_model=ConnectionProbeResult)
async def test_draft(
    command: TestConnectionDraftCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ConnectionProbeResult:
    """只探测当前草稿；释放认证读取事务后外部I/O，不登记连接或保存凭据。"""
    actor.require(Permission.CONNECTION_MANAGE)
    await session.rollback()
    return await ConnectionInspectionService.probe_draft(
        command, actor, trusted_ca_dir=settings.trusted_ca_dir,
        allowed_hosts=settings.outbound_host_allowlist,
    )


@router.get("/{connection_id}")
async def get(
    connection_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> dict[str, Any]:
    """读取公开登记信息。"""
    return await ConnectionService(session, settings).describe(connection_id, actor)


@router.post("/{connection_id}/revisions")
async def revise(
    connection_id: str,
    command: ReviseConnectionCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """新版本必须显式 CAS，不覆盖旧运行配置。"""
    return await ConnectionService(session, settings).revise(connection_id, command, actor)


@router.post("/{connection_id}/rotate-credential")
async def rotate(
    connection_id: str,
    command: RotateCredentialCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """先真实测试新凭据，再 CAS 代次切换；旧池在后续租约中排空。"""
    return await ConnectionService(session, settings).rotate(connection_id, command, actor)


@router.post("/{connection_id}/test")
async def test(
    connection_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> dict[str, object]:
    """返回真实连接测试结论，不把登记成功当成连接成功。"""
    service = ConnectionInspectionService(session, settings)
    prepared = await service.prepare(ConnectionInspectionQuery(connection_id=connection_id), actor)
    await session.rollback()
    result = await service.probe(
        prepared,
        trusted_ca_dir=service.settings.trusted_ca_dir,
        allowed_hosts=service.settings.outbound_host_allowlist,
    )
    await service.verify(prepared, actor)
    await session.rollback()
    return result.model_dump()


@router.patch("/{connection_id}")
async def update_state(
    connection_id: str,
    command: ConnectionStateCommand,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """停用先落库再通知本进程池排空，其他进程 resolver 同样实时拒绝。"""
    service = ConnectionService(session, settings)
    result = await service.set_enabled(connection_id, command.enabled, actor)
    if not command.enabled:
        await request.app.state.runtime.pools.drain(actor.tenant_id, connection_id)
    return result


@router.get("/{connection_id}/revisions")
async def history(
    connection_id: str,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """公开固定修订和凭据兼容状态，软删除后仍保留审计读取。"""
    return await ConnectionService(session, settings).history(
        connection_id, actor, limit=limit, offset=offset
    )


@router.delete("/{connection_id}")
async def delete(
    connection_id: str,
    command: DeleteConnectionCommand,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    """软删除拒绝未来新租约，本进程已有租约按有界期限排空。"""
    result = await ConnectionService(session, settings).delete(connection_id, command, actor)
    await request.app.state.runtime.pools.drain(actor.tenant_id, connection_id)
    return result


@router.get("/{connection_id}/metrics")
async def metrics(
    connection_id: str,
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, object]:
    """当前 API 进程中此租户/连接的指标，不能代表整个 Worker 集群。"""
    actor.require(Permission.CONNECTION_MANAGE)
    await ConnectionService(session, settings).get(connection_id, actor)
    return {
        "scope": "api_process_connection",
        "collected_at": datetime.now(UTC).isoformat(),
        "workers_included": False,
        "process": request.app.state.runtime.pools.process_identity.model_dump(),
        "pool_snapshots": [
            item.model_dump(mode="json")
            for item in request.app.state.runtime.pools.snapshots(
                tenant_id=actor.tenant_id, connection_id=connection_id
            )
        ],
        "metrics": request.app.state.runtime.pools.metrics(
            tenant_id=actor.tenant_id, connection_id=connection_id
        ),
    }
