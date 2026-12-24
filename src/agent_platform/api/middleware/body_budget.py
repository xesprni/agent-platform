"""请求正文逐块限长并按总读取期限约束，响应流不受正文期限影响。"""

import asyncio
import re
import time
from typing import Final

from fastapi import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RequestBodyBudgetMiddleware:
    """不缓存正文；Content-Length只作预检，真实字节计数覆盖分块/伪造长度。"""

    DOCUMENT_ROUTE: Final = re.compile(r"/admin/platform/knowledge-bases/spaces/[^/]+/documents/?")
    DOCUMENT_BYTES: Final = 1024 * 1024

    def __init__(self, app: ASGIApp, max_bytes: int, timeout_seconds: float) -> None:
        self.app, self.max_bytes, self.timeout_seconds = app, max_bytes, timeout_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        maximum = self.max_bytes
        if self.DOCUMENT_ROUTE.fullmatch(scope.get("path", "")):
            maximum = min(maximum, self.DOCUMENT_BYTES)
        values = [v for k, v in scope.get("headers", []) if k.lower() == b"content-length"]
        if values:
            try:
                size = int(values[0])
                valid = len(values) == 1 and size >= 0
            except ValueError:
                valid, size = False, 0
            if not valid or size > maximum:
                code = "REQUEST_TOO_LARGE" if valid else "INVALID_CONTENT_LENGTH"
                response = JSONResponse(
                    {
                        "error": {"code": code, "message": "请求正文超出预算或长度无效"},
                        "trace_id": scope.get("state", {}).get("trace_id"),
                    },
                    status_code=413 if valid else 400,
                )
                await response(scope, receive, send)
                return
        consumed = 0
        complete = False
        deadline: float | None = None

        async def bounded_receive() -> Message:
            nonlocal consumed, complete, deadline
            if complete:
                return await receive()
            if deadline is None:
                deadline = time.monotonic() + self.timeout_seconds
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HTTPException(
                    408, detail={"code": "REQUEST_BODY_TIMEOUT", "message": "请求正文读取超时"}
                )
            try:
                async with asyncio.timeout(remaining):
                    message = await receive()
            except TimeoutError:
                raise HTTPException(
                    408, detail={"code": "REQUEST_BODY_TIMEOUT", "message": "请求正文读取超时"}
                ) from None
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > maximum:
                    raise HTTPException(
                        413, detail={"code": "REQUEST_TOO_LARGE", "message": "请求正文超出预算"}
                    )
                complete = not message.get("more_body", False)
            return message

        await self.app(scope, bounded_receive, send)
