"""维护接口。安全能力由真实人工会话提供，调试偏好不参与授权。"""

import asyncio
import time
from typing import Annotated, BinaryIO, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.diagnostics.logs import LogLimits, LogPage, LogQuery, LogReader, chunks
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.updates.contracts import ApplyUpdate, Progress
from agent_platform.modules.updates.service import UpdateCheck, UpdateService, UpdateStatus
from agent_platform.shared.contracts import DomainError


def no_store(response: Response) -> None:
    """维护页面不使用共享缓存。"""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/admin/platform", tags=["系统维护"], dependencies=[Depends(no_store)])


def require_deployment(actor: ActorDep, settings: SettingsDep) -> None:
    """主机级运维接口仅限当前部署租户。"""
    if actor.tenant_id != settings.bootstrap_tenant_id:
        raise DomainError("FORBIDDEN", "仅部署租户可管理本机维护功能", 403)


async def logs(
    settings: SettingsDep, actor: ActorDep, session: SessionDep, request: Request
) -> LogReader:
    """访问前持久审计，不保存搜索词或非法文件名。"""
    actor.require(Permission.SECURITY_AUDIT_READ)
    require_deployment(actor, settings)
    name = request.query_params.get("file", "")
    record_audit(
        session,
        actor,
        AuditEvent(
            action=f"security.logs.{request.scope['route'].name}",
            resource_id=name if LogLimits.FILE.fullmatch(name) else "logs",
        ),
    )
    await session.commit()
    return LogReader(settings.log_dir)


LogDep = Annotated[LogReader, Depends(logs)]


@router.get("/diagnostics/logs")
async def list_logs(reader: LogDep) -> list[str]:
    """列出授权目录的当前及历史角色日志。"""
    return await asyncio.to_thread(reader.files)


@router.get("/diagnostics/logs/search")
async def search_logs(reader: LogDep, query: Annotated[LogQuery, Query()]) -> LogPage:
    """按字节游标从新向旧检索。"""
    return await asyncio.to_thread(reader.read, query)


class LogDownload(StreamingResponse):
    """发送响应头失败或客户端提前断开时，异步生成器可能尚未启动。"""

    def __init__(self, stream: BinaryIO, name: str):
        self.stream = stream
        super().__init__(
            chunks(stream),
            media_type="application/x-ndjson",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()


@router.get(
    "/diagnostics/logs/download",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"application/x-ndjson": {"schema": {"type": "string", "format": "binary"}}}
        }
    },
)
async def download_log(
    reader: LogDep, file: Annotated[str, Query(max_length=40)]
) -> StreamingResponse:
    """打开后才构造文件名响应头，不重开用户可替换的路径。"""
    stream = await asyncio.to_thread(reader.open, file)
    return LogDownload(stream, file)


class AuditLimits:
    """仅对状态轮询按部署、账号、进程限频。"""

    SECONDS: Final = 60
    ACTORS: Final = 512


async def updates(
    actor: ActorDep, request: Request, session: SessionDep, settings: SettingsDep
) -> UpdateService:
    """先校验部署归属和安装配置，首次查看审计成功后才开始节流。"""
    actor.require(Permission.SECURITY_MANAGE)
    require_deployment(actor, settings)
    service: UpdateService = request.app.state.updates
    name = request.scope["route"].name
    if name == "apply_update":
        service.require_executor()
    event = AuditEvent(action=f"security.updates.{name}", resource_id="platform")
    if name != "update_status":
        record_audit(session, actor, event)
        await session.commit()
        return service
    key = (actor.tenant_id, actor.internal_id)
    async with service.audit_lock:
        audits = service.status_audits
        if key not in audits or time.monotonic() - audits[key] >= AuditLimits.SECONDS:
            record_audit(session, actor, event)
            await session.commit()
            audits[key] = time.monotonic()
            audits.move_to_end(key)
            if len(audits) > AuditLimits.ACTORS:
                audits.popitem(last=False)
            return service
    # 命中已持久化的审计窗口，仅结束本次认证事务，不能占用其他账号的审计锁。
    await session.commit()
    return service


UpdateDep = Annotated[UpdateService, Depends(updates)]


@router.get("/system/updates/status")
async def update_status(service: UpdateDep) -> UpdateStatus:
    """只查询本机进度，不访问发布站。"""
    return await service.status()


@router.post("/system/updates/check")
async def check_update(service: UpdateDep) -> UpdateCheck:
    """用户显式请求才检查更新。"""
    return await service.check()


@router.post("/system/updates/apply", status_code=202)
async def apply_update(
    command: ApplyUpdate,
    service: UpdateDep,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> Progress:
    """清单复验后再次锁定会话、提交批准审计，再发送一次指令。回执丢失只能核验。"""
    instruction = await service.prepare(command)
    current = await SessionService(session, settings).lock_current_actor(actor)
    current.require(Permission.SECURITY_MANAGE)
    require_deployment(current, settings)
    record_audit(
        session,
        current,
        AuditEvent(
            action="security.updates.authorized",
            resource_id=str(command.generation),
            payload=command.model_dump(mode="json"),
        ),
    )
    await session.commit()
    progress = await service.submit(instruction)
    try:
        record_audit(
            session,
            current,
            AuditEvent(
                action="security.updates.accepted",
                resource_id=str(progress.generation),
                payload=command.model_dump(mode="json"),
            ),
        )
        await session.commit()
    except Exception:
        raise DomainError(
            "UPDATE_RESULT_UNKNOWN", "更新已受理，记录回执失败，请查看进度", 503
        ) from None
    return progress
