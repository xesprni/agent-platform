"""A2A v0.1.0 文本子集。先校验应用和预算再解析正文。"""

import asyncio
import json
from collections.abc import Callable, Coroutine
from typing import Final, Never

from fastapi import APIRouter, Request, Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.api.dependencies import DatabaseDep, MetricsDep
from agent_platform.api.open.dependencies import ApplicationDep, OpenApiError
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.bots.protocol import Card, Method, Protocol, Rpc, TaskKey, TaskSend
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size
from agent_platform.shared.schemas import JsonObject


def safe_error(exc: DomainError) -> OpenApiError:
    """仅公开固定状态语义，不回显内部授权、引擎和资源错误。"""
    codes = {
        401: ("UNAUTHENTICATED", "应用凭据无效"),
        403: ("INSUFFICIENT_SCOPE", "应用无权执行此操作"),
        404: ("NOT_FOUND", "资源不存在"),
        408: ("REQUEST_BODY_TIMEOUT", "读取请求超时"),
        409: ("CONFLICT", "任务状态或请求冲突"),
        413: ("PAYLOAD_TOO_LARGE", "内容超过应用预算"),
        422: ("INVALID_INPUT", "请求参数无效"),
        429: ("APPLICATION_RATE_LIMITED", "请求过于频繁，请稍后重试"),
    }
    if exc.status_code == 413 and exc.code == "REQUEST_TOO_LARGE":
        return OpenApiError("REQUEST_TOO_LARGE", "正文超出预算", 413)
    code, message = codes.get(exc.status_code, ("TASK_UNAVAILABLE", "服务暂不可用"))
    return OpenApiError(code, message, exc.status_code)


class ProtectedRoute(APIRoute):
    """统一覆盖鉴权依赖、正文解析及五个处理器的错误边界。"""

    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        """失败由平台 open_error 设置认证、重试和缓存头。"""
        handle = super().get_route_handler()

        async def protected(request: Request) -> Response:
            try:
                response = await handle(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except DomainError as exc:
                raise safe_error(exc) from None
            except SQLAlchemyError:
                raise OpenApiError("TASK_UNAVAILABLE", "服务暂不可用", 503) from None

        return protected


def reject_constant(value: str) -> Never:
    """阻止非 JSON 数值进入可扩展参数。"""
    raise ValueError


router = APIRouter(
    route_class=ProtectedRoute, prefix="/rpc-api/platform/a2a/bots/{bot_uid}", tags=["A2A"]
)


async def body(request: Request, access: ApplicationDep) -> bytes:
    """复用全局逐块限时与应用字节上限。"""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise OpenApiError("INVALID_INPUT", "需要 JSON 请求正文", 422)
    raw = bytearray()
    try:
        async with asyncio.timeout(ApplicationLimits.BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > access.budgets.max_body_bytes:
                    raise OpenApiError("REQUEST_TOO_LARGE", "正文超出预算", 413)
                raw.extend(chunk)
    except TimeoutError:
        raise OpenApiError("REQUEST_BODY_TIMEOUT", "读取请求超时", 408) from None
    return bytes(raw)


APPLICATION: Final[dict[str, object]] = {"security": [{"ApplicationBearer": []}]}


def task_key(task_id: str) -> TaskKey:
    """REST 路径参数与 JSON-RPC 使用相同验证，错误不能泄露输入。"""
    try:
        return TaskKey(id=task_id)
    except ValidationError:
        raise OpenApiError("INVALID_INPUT", "任务编号无效", 422) from None


@router.get("/agent.json", openapi_extra=APPLICATION)
async def discover(
    bot_uid: str,
    request: Request,
    database: DatabaseDep,
    access: ApplicationDep,
    response: Response,
) -> Card:
    """受限发现。"""
    response.headers["Cache-Control"] = "no-store"
    return await Protocol(database, access).discover(bot_uid, "")


def error(identifier: str | int | None, code: int, message: str) -> JsonObject:
    """协议错误不含原文。"""
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


@router.post("", openapi_extra=APPLICATION)
async def rpc(
    bot_uid: str,
    request: Request,
    database: DatabaseDep,
    access: ApplicationDep,
    metrics: MetricsDep,
) -> JsonObject:
    """单请求 JSON-RPC 2.0，鉴权、限流错误保持 HTTP 语义。"""
    return await envelope(bot_uid, request, database, access, metrics)


async def envelope(
    bot_uid: str,
    request: Request,
    database: DatabaseDep,
    access: ApplicationDep,
    metrics: MetricsDep,
) -> JsonObject:
    """整个信封在业务服务的结果检查之外再次计量，错误响应也受同一上限约束。"""
    result = await execute(bot_uid, request, database, access, metrics)
    try:
        check_size(result, access.budgets.max_result_bytes)
    except DomainError as exc:
        if exc.status_code != 413:
            raise
        result = error(None, -32603, "任务服务错误")
        check_size(result, access.budgets.max_result_bytes)
    return result


async def execute(
    bot_uid: str,
    request: Request,
    database: DatabaseDep,
    access: ApplicationDep,
    metrics: MetricsDep,
) -> JsonObject:
    """区分请求格式、任务冲突和服务器错误。"""
    try:
        raw = json.loads(await body(request, access), parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return error(None, -32700, "解析失败")
    try:
        call = Rpc.model_validate(raw)
    except ValidationError:
        return error(None, -32600, "无效请求")
    try:
        method = Method(call.method)
    except ValueError:
        return error(call.id, -32601, "方法不存在")
    try:
        command = (TaskSend if method == Method.SEND else TaskKey).model_validate(call.params)
        result = await Protocol(database, access, metrics).task(bot_uid, method, command)
        response: JsonObject = {"jsonrpc": "2.0", "id": call.id, "result": result}
        check_size(response, access.budgets.max_result_bytes)
        return response
    except SQLAlchemyError:
        return error(call.id, -32603, "任务服务错误")
    except ValidationError:
        return error(call.id, -32602, "参数无效，仅支持文本任务")
    except DomainError as exc:
        if exc.status_code in (401, 403, 429):
            raise safe_error(exc) from None
        if exc.status_code == 413 or exc.status_code >= 500:
            return error(call.id, -32603, "任务服务错误")
        if exc.status_code == 404:
            return error(call.id, -32001, "任务不存在")
        if exc.code == "NOT_CANCELABLE":
            return error(call.id, -32002, "任务无法取消")
        return error(call.id, -32602, "任务请求冲突或无效")


@router.post("/tasks", openapi_extra=APPLICATION)
async def send(
    bot_uid: str, request: Request, database: DatabaseDep, access: ApplicationDep
) -> JsonObject:
    """提交任务。"""
    try:
        params = TaskSend.model_validate_json(await body(request, access))
    except ValidationError:
        raise OpenApiError("INVALID_INPUT", "仅支持文本任务", 422) from None
    return await Protocol(database, access).task(bot_uid, Method.SEND, params)


@router.get("/tasks/{task_id}", openapi_extra=APPLICATION)
async def get(
    bot_uid: str, task_id: str, database: DatabaseDep, access: ApplicationDep, response: Response
) -> JsonObject:
    """查询本应用任务。"""
    response.headers["Cache-Control"] = "no-store"
    return await Protocol(database, access).task(bot_uid, Method.GET, task_key(task_id))


@router.post("/tasks/{task_id}/cancel", openapi_extra=APPLICATION)
async def cancel(
    bot_uid: str, task_id: str, database: DatabaseDep, access: ApplicationDep, metrics: MetricsDep
) -> JsonObject:
    """取消底层运行。"""
    return await Protocol(database, access, metrics).task(bot_uid, Method.CANCEL, task_key(task_id))
