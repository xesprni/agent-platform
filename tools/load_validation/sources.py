"""仅绑定 loopback 的固定延迟合成源；有界读取并跟踪关闭自有请求任务。"""

from __future__ import annotations

import asyncio
import json
from asyncio import AbstractServer, StreamReader, StreamWriter

from tools.load_validation.config import Limits
from tools.load_validation.synthetic_evidence import SyntheticSourceContract


class DelaySource:
    """HTTP 不转发、不解析任意请求体；每次响应固定一项合成数据。"""

    def __init__(self, delay_ms: int) -> None:
        if not 0 <= delay_ms <= 250:
            raise ValueError("延迟超出上限")
        self.delay_ms = delay_ms
        self.calls = 0
        self.server: AbstractServer | None = None
        self.tasks: set[asyncio.Task[None]] = set()
        self.base_url: str | None = None

    async def start(self) -> str:
        """分配随机本地端口；服务没有外部访问目标。"""
        self.server = await asyncio.start_server(
            self._accept, "127.0.0.1", 0, limit=Limits.REQUEST_BYTES
        )
        port = self.server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self.base_url

    def _accept(self, reader: StreamReader, writer: StreamWriter) -> None:
        task = asyncio.create_task(self._respond(reader, writer))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _respond(self, reader: StreamReader, writer: StreamWriter) -> None:
        try:
            async with asyncio.timeout(2):
                request = await reader.readuntil(b"\r\n\r\n")
                if not request.startswith(b"GET /sample "):
                    return
                self.calls += 1
                await asyncio.sleep(self.delay_ms / 1000)
                body = json.dumps({
                    "sample": Limits.HTTP_SAMPLE,
                    "metadata": SyntheticSourceContract.metadata(),
                }).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
                await writer.drain()
        except (
            TimeoutError,
            ConnectionError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
        ):
            pass
        finally:
            writer.close()
            try:
                async with asyncio.timeout(1):
                    await writer.wait_closed()
            except (TimeoutError, ConnectionError):
                pass

    async def close(self) -> None:
        """只取消本服务器持有的任务；调用者仍须给予总清理预算。"""
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
