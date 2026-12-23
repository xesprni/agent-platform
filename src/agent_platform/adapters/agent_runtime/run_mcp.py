"""单个 Agent 执行内的 MCP 会话复用。每次调用在原始 deadline 内重新核验远端目录。

由 AgentToolFactory 按固定 Profile 中的连接借用，最多十个。SDK 的 AnyIO 取消域
必须在同一个任务内进出，因此所有者只负责握手和释放。传输中断仅重试一次只读发现，
业务调用异常由回执层处理。验证见 tests/unit/test_backend_runtime.py。
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from mcp import ClientSession

from agent_platform.adapters.agent_runtime.mcp import (
    MCPQuerySession,
    MCPRemoteClient,
    MCPRequestLimits,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import STRING_LIST_ADAPTER


class _Owner:
    """按连接独立持有 SDK 和固定 DNS 的 HTTP 客户端，禁止跨运行传递。"""

    def __init__(self, remote: MCPRemoteClient) -> None:
        self.remote = remote
        self.ready: asyncio.Future[ClientSession] = asyncio.get_running_loop().create_future()
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(self._serve())

    async def _serve(self) -> None:
        try:
            async with self.remote.session(managed=True) as client:
                if not self.ready.done():
                    self.ready.set_result(client)
                await self.stop.wait()
        except asyncio.CancelledError:
            if not self.ready.done():
                self.ready.cancel()
            raise
        except Exception as error:
            if not self.ready.done():
                self.ready.set_exception(error)
            # 握手后流断开不重放工具，下一次借用通过 task.done() 重建。

    def matches(self, remote: MCPRemoteClient) -> bool:
        return (
            not self.task.done()
            and self.remote.config == remote.config
            and self.remote.headers == remote.headers
            and self.remote.allowed_hosts == remote.allowed_hosts
        )

    async def close(self) -> None:
        self.stop.set()
        if not self.ready.done() or self.ready.cancelled():
            self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


class RunMCPSessions:
    """每个连接串行借用。发生凭据轮换、配置变化、断开或取消时销毁旧会话。"""

    CLOSE_SECONDS: Final = 2.0

    def __init__(self) -> None:
        self._owners: dict[str, _Owner] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _discard(self, key: str) -> None:
        owner = self._owners.pop(key, None)
        if owner is not None:
            try:
                async with asyncio.timeout(self.CLOSE_SECONDS):
                    await owner.close()
            except TimeoutError:
                owner.task.cancel()

    async def close(self) -> None:
        """由运行退出栈调用，构建工具失败或取消也释放全部已建立的流。"""
        await asyncio.gather(*(self._discard(key) for key in tuple(self._owners)))
        self._locks.clear()

    async def _discover(self, key: str, remote: MCPRemoteClient) -> MCPQuerySession:
        allowed = frozenset(STRING_LIST_ADAPTER.validate_python(remote.config["allowed_tools"]))
        owner = self._owners.get(key)
        if owner is not None and not owner.matches(remote):
            await self._discard(key)
            owner = None
        while True:
            reused = owner is not None
            if owner is None:
                owner = _Owner(remote)
                self._owners[key] = owner
            try:
                session = await owner.ready
                tools = await remote._bounded_directory(session, allowed)
                return MCPQuerySession(tools=tools, _client=session)
            except DomainError:
                raise
            except Exception as error:
                controlled = remote._domain_error(error)
                if controlled is not None:
                    raise controlled from error
                if not reused:
                    raise DomainError(
                        "MCP_CONNECTION_FAILED", "MCP 连接或目录发现失败", 502
                    ) from error
                await self._discard(key)
                owner = None

    @asynccontextmanager
    async def query(self, remote: MCPRemoteClient) -> AsyncIterator[MCPQuerySession]:
        """在同一会话发现并调用，等待锁、重建连接与发送共用调用方原有期限。"""
        key = str(remote.config["id"])
        remaining = (
            remote.deadline.remaining()
            if remote.deadline
            else MCPRequestLimits.LEGACY_TIMEOUT_SECONDS
        )
        try:
            async with asyncio.timeout(remaining), self._locks.setdefault(key, asyncio.Lock()):
                try:
                    yield await self._discover(key, remote)
                except BaseException:
                    await self._discard(key)
                    raise
        except TimeoutError as error:
            raise DomainError("MCP_TIMEOUT", "MCP 操作总期限已耗尽", 504) from error
