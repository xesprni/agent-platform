"""本机免 MFA 模式的传输边界，仅服务于回环接口上的开发控制台。"""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from agent_platform.bootstrap.config import LocalConsole


class LocalConsoleMiddleware:
    """检查 ASGI 连接两端；Host 或应用自行解析的转发头不能替代回环连接。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            endpoints = (scope.get("server"), scope.get("client"))
            if not all(endpoint and endpoint[0] in LocalConsole.HOSTS for endpoint in endpoints):
                response = JSONResponse(
                    {
                        "error": {
                            "code": "LOCAL_CONSOLE_ONLY",
                            "message": "当前开发服务仅接受本机连接",
                        }
                    },
                    status_code=403,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
