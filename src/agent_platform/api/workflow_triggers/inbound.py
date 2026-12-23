"""入站HTTP及WebSocket事件；复用长期应用凭据、预算、幂等和正式Workflow接受。"""
import asyncio
import json
from uuid import UUID

from fastapi import APIRouter, Response, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.api.dependencies import DatabaseDep, SettingsDep
from agent_platform.api.open.dependencies import ApplicationDep, EvaluationBodyDep, OpenApiError
from agent_platform.api.open.router import safe_error
from agent_platform.modules.applications.access import ApplicationAccessService
from agent_platform.modules.applications.budgets import ApplicationBudgetService
from agent_platform.modules.applications.schemas import (
    ApplicationAccessContext,
    EvaluationSummary,
    ExternalEvaluationCommand,
)
from agent_platform.modules.workflow_triggers.schemas import TriggerLimits
from agent_platform.modules.workflow_triggers.service import WorkflowEventService
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/rpc-api/riskcenter/workflow-triggers", tags=["Workflow入站事件"])


@router.post("/{uid}/invoke", response_model=EvaluationSummary, status_code=202, openapi_extra={"security": [{"ApplicationBearer": []}], "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ExternalEvaluationCommand"}}}}})
async def invoke(uid: UUID, command: EvaluationBodyDep, access: ApplicationDep, database: DatabaseDep, settings: SettingsDep, response: Response) -> EvaluationSummary:
    """202仅表示Run已持久接受；最终结果沿既有evaluation地址读取。"""
    try:
        result = await WorkflowEventService(database, settings).invoke(str(uid), "HTTP", command, access)
        response.headers.update({"Location": result.result_url, "Cache-Control": "no-store"})
        return result
    except DomainError as error:
        raise safe_error(error) from None
    except SQLAlchemyError:
        raise OpenApiError("ACCEPTANCE_UNAVAILABLE", "受理结果无法确认，请用原请求标识核验", 503) from None


async def _text(socket: WebSocket, *, maximum: int, timeout_seconds: float) -> str:
    """帧有时间/字节上限；不接收二进制、不将帧正文写入错误或日志。"""
    async with asyncio.timeout(timeout_seconds):
        frame = await socket.receive()
    if frame["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(frame.get("code", 1000))
    value = frame.get("text")
    if not isinstance(value, str):
        raise DomainError("INVALID_INPUT", "只接受JSON文本帧", 422)
    if len(value) > maximum or len(value.encode()) > maximum:
        raise DomainError("REQUEST_TOO_LARGE", "消息超出应用预算", 413)
    return value


async def _application(socket: WebSocket, token: str, *, include_global: bool) -> ApplicationAccessContext:
    """每帧重新认证；凭据禁用或主体撤权不沿用握手时的旧身份。"""
    database, settings = socket.app.state.database, socket.app.state.settings
    budgets = ApplicationBudgetService(database, getattr(socket.app.state, "redis_budget", None))
    if include_global:
        await budgets.charge(token=False)
    async with database.sessions() as session:
        access = await ApplicationAccessService(session, settings).authenticate(token)
    await budgets.charge(token=False, access=access, include_global=False)
    return access


@router.websocket("/{uid}/ws")
async def websocket_events(socket: WebSocket, uid: UUID) -> None:
    """入站WS：Authorization或首帧认证，逐帧固定Workflow并返回accepted运行回执。

    不接受URL令牌和管理Cookie；有界会话只负责接受事件，不阻塞等待长Workflow结束。
    客户端断开不会取消已经接受的运行，重连后用原request_id查询或幂等重试。
    """
    capacity = socket.app.state.workflow_socket_slots
    acquired = False
    accepted = False
    try:
        try:
            async with asyncio.timeout(TriggerLimits.CAPACITY_WAIT_SECONDS):
                await capacity.acquire()
            acquired = True
        except TimeoutError:
            await socket.close(code=1013)
            return
        await ApplicationBudgetService(socket.app.state.database, getattr(socket.app.state, "redis_budget", None)).charge(token=False)
        await socket.accept()
        accepted = True
        headers = socket.headers.getlist("authorization")
        if headers:
            if len(headers) != 1 or len(parts := headers[0].split(" ")) != 2 or parts[0].lower() != "bearer":
                raise DomainError("UNAUTHENTICATED", "需要应用Bearer凭据", 401)
            token = parts[1]
        else:
            raw = await _text(socket, maximum=TriggerLimits.AUTH_BYTES, timeout_seconds=TriggerLimits.AUTH_SECONDS)
            try:
                auth = json.loads(raw)
            except ValueError:
                raise DomainError("UNAUTHENTICATED", "首帧须提供应用认证", 401) from None
            if not isinstance(auth, dict) or set(auth) != {"type", "access_token"} or auth.get("type") != "authenticate" or not isinstance(auth.get("access_token"), str):
                raise DomainError("UNAUTHENTICATED", "首帧须提供应用认证", 401)
            token = auth["access_token"]
        access = await _application(socket, token, include_global=False)
        await WorkflowEventService(socket.app.state.database, socket.app.state.settings).prepare(str(uid), "WEBSOCKET", access)
        await socket.send_json({"type": "ready", "trigger_id": str(uid)})
        for _ in range(TriggerLimits.MAX_MESSAGES):
            raw = await _text(socket, maximum=access.budgets.max_body_bytes, timeout_seconds=TriggerLimits.IDLE_SECONDS)
            access = await _application(socket, token, include_global=True)
            if len(raw.encode()) > access.budgets.max_body_bytes:
                raise DomainError("REQUEST_TOO_LARGE", "消息超出当前应用预算", 413)
            try:
                command = ExternalEvaluationCommand.model_validate_json(raw)
            except ValidationError:
                await socket.send_json({"type": "error", "error": {"code": "INVALID_INPUT", "message": "消息不符合Workflow事件契约"}})
                continue
            result = await WorkflowEventService(socket.app.state.database, socket.app.state.settings).invoke(str(uid), "WEBSOCKET", command, access)
            await socket.send_json({"type": "accepted", **result.model_dump(mode="json")})
        await socket.close(code=1000)
    except WebSocketDisconnect:
        pass
    except (DomainError, TimeoutError, SQLAlchemyError) as error:
        if accepted:
            safe = safe_error(error) if isinstance(error, DomainError) else OpenApiError("TRIGGER_UNAVAILABLE", "连接超时或依赖暂不可用，请用原请求标识核验", 503)
            await socket.send_json({"type": "error", "error": {"code": safe.code, "message": safe.message}})
        await socket.close(code=1008)
    finally:
        if acquired:
            capacity.release()
