"""开放API的独立认证与流式体积预算，管理依赖不能接受此票据。"""

import asyncio
from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.api.dependencies import DatabaseDep, SettingsDep
from agent_platform.modules.applications.access import ApplicationAccessService
from agent_platform.modules.applications.budgets import ApplicationBudgetService
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.schemas import (
    ApplicationAccessContext,
    ExternalEvaluationCommand,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import request_trace_id


class OpenApiError(DomainError):
    """协议错误保留Bearer challenge及预算响应头。"""


async def open_error(request: Request, error: OpenApiError) -> JSONResponse:
    """统一脱敏业务错误，不回显验证输入。"""
    headers = {"Cache-Control": "no-store"}
    if error.status_code == 401:
        headers["WWW-Authenticate"] = 'Bearer realm="open-api", error="invalid_token"'
    if error.code == "INSUFFICIENT_SCOPE":
        headers["WWW-Authenticate"] = 'Bearer realm="open-api", error="insufficient_scope"'
    if error.status_code == 429:
        headers["Retry-After"] = str(ApplicationLimits.RETRY_AFTER_SECONDS)
    return JSONResponse(
        {
            "error": {"code": error.code, "message": error.message},
            "trace_id": request_trace_id.get(),
        },
        status_code=error.status_code,
        headers=headers,
    )


async def get_application(
    request: Request, database: DatabaseDep, settings: SettingsDep
) -> ApplicationAccessContext:
    """限入口及当前应用调用量；每请求独立Session，数据库失败不使用旧授权。"""
    try:
        budgets = ApplicationBudgetService(database, getattr(request.app.state, "redis_budget", None))
        await budgets.charge(token=False)
        headers = request.headers.getlist("authorization")
        if len(headers) != 1:
            raise DomainError("UNAUTHENTICATED", "需要应用Bearer令牌", 401)
        auth = headers[0].split(" ")
        if len(auth) != 2 or auth[0].lower() != "bearer":
            raise DomainError("UNAUTHENTICATED", "需要应用Bearer令牌", 401)
        async with database.sessions() as session:
            access = await ApplicationAccessService(session, settings).authenticate(auth[1])
        # 仅记录已认证的服务身份，确保限流及后续拒绝归入正确的租户审计。
        request.state.authenticated_actor = access.actor
        await budgets.charge(token=False, access=access, include_global=False)
        return access
    except DomainError as error:
        raise OpenApiError(error.code, error.message, error.status_code) from None
    except SQLAlchemyError:
        raise OpenApiError("AUTHORIZATION_UNAVAILABLE", "当前应用授权不可确认", 503) from None


ApplicationDep = Annotated[ApplicationAccessContext, Depends(get_application)]


async def evaluation_body(request: Request, access: ApplicationDep) -> ExternalEvaluationCommand:
    """认证与当前预算先完成，再流式限长，最后才解码JSON与验证正文。"""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise OpenApiError("INVALID_INPUT", "需要JSON请求正文", 422)
    body = bytearray()
    try:
        async with asyncio.timeout(ApplicationLimits.BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > access.budgets.max_body_bytes:
                    raise OpenApiError("REQUEST_TOO_LARGE", "请求正文超过应用预算", 413)
                body.extend(chunk)
    except TimeoutError:
        raise OpenApiError("REQUEST_BODY_TIMEOUT", "业务正文读取超时", 408) from None

    try:
        return ExternalEvaluationCommand.model_validate_json(body)
    except ValidationError:
        raise OpenApiError("INVALID_INPUT", "业务输入不符合开放接口契约", 422) from None


EvaluationBodyDep = Annotated[ExternalEvaluationCommand, Depends(evaluation_body)]
