"""Agent 公开正文的有界合并与计时刷新。

Worker 将 SDK 的消息片段交给 ``append``，并通过 ``iterate`` 消费同一图流。
每次模型首段立即写入，余量按字符数、等待时间或 SDK 末片段刷新；事件写入由
调用者注入，继续使用原运行的 ORM fencing。本模块不保存工具参数或内部推理。
计时到期只刷新正文，不取消模型请求；退出时等待唯一读取任务停止，之后由
Worker 关闭原图及 checkpoint。单元与真实 Worker 测试覆盖这两层生命周期。
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import Final

from langchain_core.messages import AIMessage, AIMessageChunk


class ReplyStreamLimits:
    """保留既有事件合并阈值；超大片段原样发送，不按字符截断回复。"""

    CHUNK_CHARACTERS: Final = 256


class AgentReplyStream:
    """单一消费者拥有缓冲区；没有后台事件写入者或无界中转队列。"""

    def __init__(self, emit: Callable[[str], Awaitable[None]], *, flush_seconds: float) -> None:
        """``emit`` 写入公开正文；``flush_seconds`` 是正数秒数，由 Settings 校验。"""
        self._emit = emit
        self._flush_seconds = flush_seconds
        self._buffered = ""
        self._flush_at: float | None = None
        self._first = True

    async def append(self, message: AIMessage) -> None:
        """仅接纳公开文本；完整非流式回复和末片段均结束本次缓冲。"""
        text = message.text
        if text:
            if not self._buffered:
                self._flush_at = asyncio.get_running_loop().time() + self._flush_seconds
            self._buffered += text
            if self._first or len(self._buffered) >= ReplyStreamLimits.CHUNK_CHARACTERS:
                self._first = False
                await self.flush()
        # 锁定版本的 LangChain 会补发 last（包括空片段）；LangGraph messages 原样转发。
        # 不以 values 中的历史 AIMessage 推断新回复，避免恢复/工具状态重复发送正文。
        if not isinstance(message, AIMessageChunk) or message.chunk_position == "last":
            await self.flush()
            self._first = True

    async def flush(self) -> None:
        """先移出正文再写入；确认丢失时异常收尾不能重复提交同一段。"""
        pending, self._buffered = self._buffered, ""
        self._flush_at = None
        if pending:
            await self._emit(pending)

    async def iterate[T](self, source: AsyncIterator[T]) -> AsyncGenerator[T, None]:
        """保留一个未完成读取，计时刷新不取消它；调用者须用 aclosing 确保退出。

        读取或事件持久化失败原样抛出；调用者负责原图关闭后的部分输出收尾。
        不在这里关闭 source，避免与执行中的 anext 并发调用 aclose。
        """
        pending: asyncio.Task[T] | None = None
        try:
            while True:
                if pending is None:
                    pending = asyncio.create_task(self._next(source))
                timeout = self._wait_seconds()
                if timeout == 0:
                    await self.flush()
                    continue
                done, _ = await asyncio.wait({pending}, timeout=timeout)
                if not done:
                    await self.flush()
                    continue
                try:
                    item = pending.result()
                except StopAsyncIteration:
                    pending = None
                    await self.flush()
                    return
                pending = None
                yield item
        finally:
            if pending is not None:
                pending.cancel()
                # 同时取走已完成读取的异常；不能让它遮蔽消费者的原始失败。
                await asyncio.gather(pending, return_exceptions=True)

    def _wait_seconds(self) -> float | None:
        if self._flush_at is None:
            return None
        return max(0, self._flush_at - asyncio.get_running_loop().time())

    @staticmethod
    async def _next[T](source: AsyncIterator[T]) -> T:
        return await anext(source)
