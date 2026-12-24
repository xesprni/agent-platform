"""CLI 接入管理。身份来自管理台会话，执行器来自进程装配。"""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Annotated

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.modules.agent_cli.contracts import (
    CliCheck,
    CliConnect,
    CliConnection,
    CliHealth,
    CliPage,
    CliPreset,
    CliProgress,
    CliReceipt,
    CliRevision,
    CliRotateKey,
    CliToggle,
    CliUpgrade,
    LoginRequest,
    LoginView,
)
from agent_platform.modules.agent_cli.service import CliService
from agent_platform.modules.audit.http_rejection import record_http_rejection
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/admin/platform/agent-cli", tags=["Agent CLI"])


def service(request: Request, session: SessionDep, settings: SettingsDep) -> CliService:
    """依赖按请求构建，共享当前进程并发名额。"""
    return CliService(session, settings, request.app.state.runtime.cli)


ServiceDep = Annotated[CliService, Depends(service)]


@router.get("/presets")
async def presets(cli: ServiceDep, actor: ActorDep) -> list[CliPreset]:
    """在 API 隔离运行环境检测预设，Worker 调用前独立复核。"""
    return await cli.presets(actor)


@router.get("/connections")
async def connections(
    cli: ServiceDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 25
) -> CliPage:
    """分页读取当前租户的连接。"""
    return await cli.connections(actor, offset, limit)


@router.post("/connections", status_code=201)
async def connect(cli: ServiceDep, actor: ActorDep, command: CliConnect) -> CliReceipt:
    """验证并原子保存连接与私有草稿。"""
    return await cli.connect(command, actor)


@router.post("/connections/{asset_id}/verify")
async def verify(
    asset_id: str, cli: ServiceDep, actor: ActorDep, command: CliRevision
) -> CliHealth:
    """验证指定连接，可能产生模型费用。"""
    return await cli.verify(asset_id, command, actor)


@router.post("/connections/{asset_id}/check")
async def check(asset_id: str, cli: ServiceDep, actor: ActorDep, command: CliRevision) -> CliCheck:
    """检查批准目标和版本优先级。"""
    return await cli.check(asset_id, command, actor)


class CliStream(StreamingResponse):
    """逐行发送受控阶段反馈，禁止中间代理缓存。"""

    media_type = "application/x-ndjson"

    def __init__(
        self, events: AsyncIterator[str], steps: AsyncGenerator[CliProgress, None]
    ) -> None:
        super().__init__(events, headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        self.steps = steps

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """响应头或首块发送时断开也必须归还预检已取得的并发名额。"""
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await self.steps.aclose()


@router.post(
    "/connections/{asset_id}/upgrade",
    response_class=StreamingResponse,
    status_code=200,
    response_model=CliProgress,
    responses={
        200: {
            "content": {
                CliStream.media_type: {"schema": {"$ref": "#/components/schemas/CliProgress"}}
            },
            "description": "逐行发送 CliProgress，最终回执表示提交事实",
        }
    },
)
async def upgrade(
    asset_id: str, cli: ServiceDep, actor: ActorDep, command: CliUpgrade, request: Request
) -> CliStream:
    """首条进度前完成授权、目标及并发预检，HTTP 拒绝由统一异常处理器审计。"""
    steps = cli.upgrade(asset_id, command, actor)
    first = await anext(steps)

    async def events() -> AsyncIterator[str]:
        yield first.model_dump_json() + "\n"
        try:
            async for step in steps:
                yield step.model_dump_json() + "\n"
            return
        except DomainError as error:
            failure = CliProgress(
                message=error.message, error_code=error.code, status=error.status_code
            )
        except Exception:
            failure = CliProgress(
                message="升级结果未知，请重新检测并核对连接修订",
                error_code="CLI_UPGRADE_RESULT_UNKNOWN",
                status=500,
            )
        # 必须在发送错误行之前释放业务事务。异常也走统一拒绝审计，禁止转发驱动原文。
        if cli.session.in_transaction():
            await cli.session.rollback()
        await record_http_rejection(
            request, failure.status or 500, failure.error_code or "CLI_UPGRADE_ERROR"
        )
        yield failure.model_dump_json() + "\n"

    return CliStream(events(), steps)


@router.post("/connections/{asset_id}/enabled")
async def enabled(
    asset_id: str, cli: ServiceDep, actor: ActorDep, command: CliToggle
) -> CliConnection:
    """按预期修订启停租户范围的 CLI 连接。"""
    return await cli.toggle(asset_id, command, actor)


@router.post("/connections/{asset_id}/api-key")
async def replace_key(
    asset_id: str, command: CliRotateKey, cli: ServiceDep, actor: ActorDep
) -> CliReceipt:
    """验证并替换 API Key，旧认证立即失效。"""
    return await cli.rotate_key(asset_id, command, actor)


@router.post("/logins", status_code=201)
async def begin_login(
    command: LoginRequest, cli: ServiceDep, actor: ActorDep, response: Response
) -> LoginView:
    """发起限时官方设备码登录，不接收回调、口令或令牌。"""
    response.headers["Cache-Control"] = "no-store"
    return await cli.begin(command, actor)


@router.get("/logins/{login_id}")
async def poll_login(
    login_id: str, cli: ServiceDep, actor: ActorDep, response: Response
) -> LoginView:
    """仅原管理台会话可读取挑战和验证状态。"""
    response.headers["Cache-Control"] = "no-store"
    return await cli.poll(login_id, actor)


@router.delete("/logins/{login_id}", status_code=204)
async def cancel_login(login_id: str, cli: ServiceDep, actor: ActorDep) -> None:
    """取消等待并销毁隔离环境。"""
    await cli.cancel(login_id, actor)


@router.post("/logins/{login_id}/finish")
async def finish_login(login_id: str, cli: ServiceDep, actor: ActorDep) -> CliReceipt:
    """一次性消费验证结果，创建草稿或替换目标连接的当前凭据。"""
    return await cli.finish(login_id, actor)
