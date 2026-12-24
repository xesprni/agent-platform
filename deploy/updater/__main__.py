"""受限 Unix 套接字服务。安装相同版本的 agent-platform 后在项目根目录运行。"""

import argparse
import asyncio
import hmac
import os
import re
import socket
import stat
import time

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError

from agent_platform.api.middleware.body_budget import RequestBodyBudgetMiddleware
from agent_platform.modules.updates.contracts import (
    Instruction,
    Progress,
    ReleaseLimits,
    authenticate_body,
    bearer,
)
from agent_platform.shared.contracts import DomainError

from .compose import Compose, HostSettings, trusted_path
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
        if not hmac.compare_digest(supplied, f"Bearer {bearer(token)}".encode()):
            raise HTTPException(403)

    @app.get("/status")
    async def status(request: Request) -> Progress:
        authorize(request)
        return engine.progress

    @app.post("/apply", status_code=202)
    async def apply(request: Request) -> Progress:
        authorize(request)
        body = await request.body()
        stamp = request.headers.get("x-timestamp", "")
        if (
            not re.fullmatch("[0-9]{10}", stamp)
            or abs(int(time.time()) - int(stamp)) > ReleaseLimits.CLOCK_SKEW
            or not hmac.compare_digest(
                request.headers.get("x-signature", "").encode(),
                authenticate_body(token, body, stamp).encode(),
            )
        ):
            raise HTTPException(403)
        try:
            return await asyncio.to_thread(engine.accept, Instruction.model_validate_json(body))
        except DomainError as error:
            raise HTTPException(error.status_code) from None
        except ValidationError:
            raise HTTPException(422) from None

    return app


def main() -> None:
    """先获取项目锁再绑定私有目录中的套接字，目录由部署者设置所属组。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--initialize", action="store_true", help="首次从批准的运行镜像建立宿主基线后退出"
    )
    initialize = parser.parse_args().initialize
    settings = HostSettings()
    if initialize:
        Engine(settings, Compose(settings), initialize=True).close()
        return
    path = settings.executor_socket
    trusted_path(path.parent, directory=True, socket_parent=True)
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
