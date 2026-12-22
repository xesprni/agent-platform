"""在 SDK 文件中间件外包受管工具入口，覆盖其提前拒绝与结果处理。

SDK 按名称替换默认 FilesystemMiddleware，并将该槽位放在自定义中间件之前。
因此单独追加 guard 无法观察 SDK 的提前返回。本适配器保留 SDK 文件、媒体及
结果卸载逻辑，只组合公开异步 hook；预算、授权、事件和错误恢复仍由原 guard
负责，不复制执行器，也不修改第三方实现。
"""

from collections.abc import Awaitable, Callable
from typing import Any

from deepagents.backends import StateBackend
from deepagents.middleware.filesystem import FilesystemMiddleware, FsToolName
from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

ToolHandler = Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]
ToolGuard = Callable[[ToolCallRequest, ToolHandler], Awaitable[ToolMessage | Command[Any]]]


class ManagedFilesystemMiddleware(FilesystemMiddleware):
    """保留默认文件槽位，先复验/计数，再进入 SDK 及真实工具。"""

    def __init__(self, *, backend: StateBackend, tools: list[FsToolName], guard: ToolGuard) -> None:
        super().__init__(backend=backend, tools=tools)
        self._guard = guard

    @property
    def name(self) -> str:
        """替换现有槽位，不能注册第二套文件工具或重复执行 guard。"""
        return "FilesystemMiddleware"

    async def awrap_tool_call(self, request: ToolCallRequest, handler: ToolHandler) -> ToolMessage | Command[Any]:
        """所有工具包括 SDK 提前拒绝均经过同一受管边界，取消/未知异常原样传播。"""
        sdk_handler = super().awrap_tool_call

        async def invoke_sdk(current: ToolCallRequest) -> ToolMessage | Command[Any]:
            return await sdk_handler(current, handler)

        return await self._guard(request, invoke_sdk)
