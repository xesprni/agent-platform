"""受限 Unix 套接字服务。安装相同版本的 agent-platform 后在项目根目录运行。"""

import hmac
import os
import socket
import stat

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError

from agent_platform.api.middleware.body_budget import RequestBodyBudgetMiddleware
from agent_platform.modules.updates.contracts import (
    Instruction,
    Progress,
    ReleaseLimits,
    authenticate_body,
)
from agent_platform.shared.contracts import DomainError

from .compose import Compose, HostSettings
from .engine import Engine


def create_executor(engine: Engine) -> FastAPI:
    """只暴露带鉴权的状态和单向更新指令，不接受 Docker 命令。"""
    token = engine.settings.executor_token.get_secret_value()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        RequestBodyBudgetMiddleware, max_bytes=ReleaseLimits.COMMAND_BYTES, timeout_seconds=5
    )

    def authorize(request: Request) -> None:
        supplied = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(supplied, f"Bearer {token}".encode()):
            raise HTTPException(403)

    @app.get("/status")
    async def status(request: Request) -> Progress:
        authorize(request)
        return engine.progress

    @app.post("/apply", status_code=202)
    async def apply(request: Request) -> Progress:
        authorize(request)
        body = await request.body()
        if not hmac.compare_digest(
            request.headers.get("x-signature", "").encode(), authenticate_body(token, body).encode()
        ):
            raise HTTPException(403)
        try:
            return engine.accept(Instruction.model_validate_json(body))
        except DomainError as error:
            raise HTTPException(error.status_code) from None
        except ValidationError:
            raise HTTPException(422) from None

    return app


def main() -> None:
    """先获取项目锁再绑定私有目录中的套接字，目录由部署者设置所属组。"""
    settings = HostSettings()
    path = settings.executor_socket
    if not path.is_absolute() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o022:
        raise ValueError("请使用仅宿主服务可写的绝对套接字目录")
    engine = Engine(settings, Compose(settings))
    try:
        if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):
            path.unlink()
        os.umask(0o117)
        with socket.socket(socket.AF_UNIX) as endpoint:
            endpoint.bind(str(path))
            path.chmod(0o660)
            config = uvicorn.Config(
                create_executor(engine), access_log=False, limit_concurrency=16, proxy_headers=False
            )
            uvicorn.Server(config).run(sockets=[endpoint])
    finally:
        engine.close()


if __name__ == "__main__":
    main()
