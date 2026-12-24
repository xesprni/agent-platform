"""A2A v0.1.0 文本子集。先校验应用和预算再解析正文。"""

import asyncio
import json
from typing import Final

from fastapi import APIRouter, Request, Response
from pydantic import ValidationError

from agent_platform.api.dependencies import DatabaseDep
from agent_platform.api.open.dependencies import ApplicationDep, OpenApiError
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.bots.protocol import Card, Method, Protocol, Rpc, TaskKey, TaskSend
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

router = APIRouter(prefix="/rpc-api/platform/a2a/bots/{bot_uid}", tags=["A2A"])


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
    return await Protocol(database, access).discover(bot_uid, str(request.base_url))


def error(identifier: str | int | None, code: int, message: str) -> JsonObject:
    """协议错误不含原文。"""
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


@router.post("", openapi_extra=APPLICATION)
async def rpc(
    bot_uid: str,
    request: Request,
    database: DatabaseDep,
    access: ApplicationDep,
    response: Response,
) -> JsonObject:
    """单请求 JSON-RPC 2.0，鉴权、限流错误保持 HTTP 语义。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        raw = json.loads(await body(request, access))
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
        result = await Protocol(database, access).task(bot_uid, method, command)
        return {"jsonrpc": "2.0", "id": call.id, "result": result}
    except ValidationError:
        return error(call.id, -32602, "参数无效，仅支持文本任务")
    except DomainError as exc:
        if exc.status_code in (401, 403, 429):
            raise OpenApiError(exc.code, "应用无法访问当前任务", exc.status_code) from None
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
    bot_uid: str, task_id: str, database: DatabaseDep, access: ApplicationDep
) -> JsonObject:
    """取消底层运行。"""
    return await Protocol(database, access).task(bot_uid, Method.CANCEL, task_key(task_id))
