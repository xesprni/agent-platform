"""纯 ASGI 请求关联与安全完成日志，逐块透传 SSE，finally 清理请求上下文。"""

import asyncio
import logging
import time
from typing import Final
from uuid import uuid4

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agent_platform.api.middleware.access_fields import safe_request_path
from agent_platform.modules.audit.http_rejection import record_http_rejection
from agent_platform.shared.observability.prometheus_http import HttpPrometheusMetrics
from agent_platform.shared.request_context import request_trace_id, write_event

logger = logging.getLogger("agent_platform.http")


class RequestLogDefaults:
    """指标仅用固定方法和路由模板，实际访问路径脱敏后只进入日志。"""

    METHODS: Final[frozenset[str]] = frozenset(
        {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
    )
    TRACE_HEADER: Final[bytes] = b"x-trace-id"


class RequestLoggingMiddleware:
    """每请求新建服务端 UUID，统一响应头/错误/日志；不信任客户端 trace header。"""

    def __init__(self, app: ASGIApp, metrics: HttpPrometheusMetrics | None = None) -> None:
        self.app = app
        self.metrics = metrics
        # Uvicorn 默认只配置自己的 logger；业务 INFO 必须有可用 handler 才是实际日志。
        logger.setLevel(logging.INFO)
        if not logger.hasHandlers():
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            logger.addHandler(handler)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        trace_id = str(uuid4())
        token = request_trace_id.set(trace_id)
        scope.setdefault("state", {})["trace_id"] = trace_id
        started = time.monotonic()
        status = 500
        response_started = False
        response_finished = False
        unexpected_error = False
        disconnected = False

        async def correlated_send(message: Message) -> None:
            nonlocal status, response_started, response_finished
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != RequestLogDefaults.TRACE_HEADER
                ]
                message = {
                    **message,
                    "headers": [*headers, (RequestLogDefaults.TRACE_HEADER, trace_id.encode())],
                }
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                response_finished = True
            await send(message)

        async def correlated_receive() -> Message:
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        try:
            await self.app(scope, correlated_receive, correlated_send)
        except asyncio.CancelledError:
            disconnected = True
            raise
        except Exception:
            # 禁止异常文本/traceback 将模型、驱动或请求中的秘密写入访问日志。
            unexpected_error = True
            if not response_started:
                response = JSONResponse(
                    status_code=500,
                    content={
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "请求处理失败，请使用关联标识联系管理员",
                        },
                        "trace_id": trace_id,
                    },
                )
                await response(scope, receive, correlated_send)
            elif not response_finished:
                # SSE 已开始不能改 HTTP 状态；终止本流，由客户端既有恢复协议重连。
                await correlated_send(
                    {"type": "http.response.body", "body": b"", "more_body": False}
                )
        finally:
            try:
                elapsed = time.monotonic() - started
                if (
                    status >= 400
                    and not scope.get("state", {}).get("rejection_audited")
                    and scope.get("app") is not None
                ):
                    await record_http_rejection(Request(scope), status, "HTTP_" + str(status))
                route = scope.get("route")
                route_path = getattr(route, "path", "<unmatched>")
                method = scope.get("method", "OTHER")
                actor = scope.get("state", {}).get("authenticated_actor")
                if self.metrics is not None:
                    self.metrics.observe(
                        method, route_path, status, elapsed, unexpected_error or disconnected
                    )
                write_event(
                    logger,
                    "http.request.completed",
                    {
                        "trace_id": trace_id,
                        "path": safe_request_path(scope.get("path", "/")),
                        "source_ip": scope.get("client", (None,))[0]
                        if scope.get("client")
                        else None,
                        "actor_id": getattr(actor, "id", None),
                        "tenant_id": getattr(actor, "tenant_id", None),
                        "outcome": "disconnected"
                        if disconnected
                        else "error"
                        if unexpected_error
                        else "completed",
                        "method": method if method in RequestLogDefaults.METHODS else "OTHER",
                        "route": route_path[:256] if isinstance(route_path, str) else "<unmatched>",
                        "status": status,
                        "elapsed_ms": round(elapsed * 1000, 3),
                        "error_code": "INTERNAL_ERROR" if unexpected_error else None,
                    },
                )
            finally:
                request_trace_id.reset(token)
