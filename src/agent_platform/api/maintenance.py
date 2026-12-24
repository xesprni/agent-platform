"""维护接口。安全能力由真实人工会话提供，调试偏好不参与授权。"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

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


async def logs(
    settings: SettingsDep, actor: ActorDep, session: SessionDep, request: Request
) -> LogReader:
    """访问前持久审计，不保存搜索词或非法文件名。"""
    actor.require(Permission.SECURITY_AUDIT_READ)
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


@router.get("/diagnostics/logs/download", response_class=StreamingResponse)
async def download_log(
    reader: LogDep, file: Annotated[str, Query(max_length=40)]
) -> StreamingResponse:
    """打开后才构造文件名响应头，不重开用户可替换的路径。"""
    stream = await asyncio.to_thread(reader.open, file)
    return StreamingResponse(
        chunks(stream),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{file}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(stream.close),
    )


async def updates(actor: ActorDep, request: Request, session: SessionDep) -> UpdateService:
    """权限检查后结束认证事务，出站期间不占用数据库连接。"""
    actor.require(Permission.SECURITY_MANAGE)
    record_audit(
        session,
        actor,
        AuditEvent(
            action=f"security.updates.{request.scope['route'].name}", resource_id="platform"
        ),
    )
    await session.commit()
    return request.app.state.updates


UpdateDep = Annotated[UpdateService, Depends(updates)]


@router.get("/system/updates/status")
async def update_status(service: UpdateDep) -> UpdateStatus:
    """只查询本机进度，不访问发布站。"""
    return await service.status()


@router.get("/system/updates/check")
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
