"""公开正文的首段、时间窗口、模型边界和流读取清理契约。"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing

import pytest
from langchain_core.messages import AIMessageChunk

from agent_platform.modules.agents.reply_stream import AgentReplyStream


async def test_each_model_first_piece_and_last_marker_flush_without_duplicates():
    emitted: list[str] = []

    async def emit(text: str) -> None:
        emitted.append(text)

    replies = AgentReplyStream(emit, flush_seconds=1)
    await replies.append(AIMessageChunk(content="首段"))
    assert emitted == ["首段"]
    await replies.append(AIMessageChunk(content="余量"))
    assert emitted == ["首段"]
    await replies.append(AIMessageChunk(content="", chunk_position="last"))
    assert emitted == ["首段", "余量"]
    await replies.append(AIMessageChunk(content="第二次首段"))
    assert emitted == ["首段", "余量", "第二次首段"]
    await replies.append(AIMessageChunk(content="尾部", chunk_position="last"))
    await replies.flush()
    assert "".join(emitted) == "首段余量第二次首段尾部"


async def test_tool_only_and_reasoning_chunks_do_not_consume_first_public_piece():
    emitted: list[str] = []

    async def emit(text: str) -> None:
        emitted.append(text)

    replies = AgentReplyStream(emit, flush_seconds=1)
    await replies.append(
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {"name": "test", "args": "{}", "id": "tool", "index": 0},
            ],
        )
    )
    await replies.append(AIMessageChunk(content=[{"type": "reasoning", "text": "内部内容"}]))
    assert emitted == []
    await replies.append(
        AIMessageChunk(
            content=[
                {"type": "text", "text": "公开正文"},
                {"type": "thinking", "text": "内部内容"},
            ]
        )
    )
    assert emitted == ["公开正文"]


async def test_character_threshold_keeps_exact_order_and_final_tail():
    emitted: list[str] = []

    async def emit(text: str) -> None:
        emitted.append(text)

    replies = AgentReplyStream(emit, flush_seconds=1)
    await replies.append(AIMessageChunk(content="首段"))
    for _ in range(256):
        await replies.append(AIMessageChunk(content="字"))
    assert emitted == ["首段", "字" * 256]
    await replies.append(AIMessageChunk(content="尾", chunk_position="last"))
    assert "".join(emitted) == "首段" + "字" * 256 + "尾"


async def test_timer_flushes_without_another_chunk_and_does_not_cancel_source():
    emitted: list[str] = []
    tail_written = asyncio.Event()
    release = asyncio.Event()
    source_closed = asyncio.Event()

    async def emit(text: str) -> None:
        emitted.append(text)
        if text == "暂停前余量":
            tail_written.set()

    async def source() -> AsyncGenerator[AIMessageChunk, None]:
        try:
            yield AIMessageChunk(content="首段")
            yield AIMessageChunk(content="暂停前余量")
            await release.wait()
            yield AIMessageChunk(content="恢复后尾部", chunk_position="last")
        finally:
            source_closed.set()

    replies = AgentReplyStream(emit, flush_seconds=0.02)

    async def consume() -> None:
        async with aclosing(source()) as stream, aclosing(replies.iterate(stream)) as frames:
            async for frame in frames:
                await replies.append(frame)

    execution = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(tail_written.wait(), timeout=1)
        assert emitted == ["首段", "暂停前余量"]
        assert not source_closed.is_set() and not execution.done()
    finally:
        release.set()
        await asyncio.wait_for(execution, timeout=1)
    assert emitted == ["首段", "暂停前余量", "恢复后尾部"]
    assert source_closed.is_set()


async def test_cancel_awaits_single_pending_read_before_source_close():
    reading = asyncio.Event()
    closed = asyncio.Event()
    writes: list[str] = []

    async def emit(text: str) -> None:
        writes.append(text)

    async def source() -> AsyncGenerator[AIMessageChunk, None]:
        try:
            yield AIMessageChunk(content="已显示")
            reading.set()
            await asyncio.Event().wait()
        finally:
            # 模拟 SDK 取消后仍须完成的 checkpoint 收尾。
            await asyncio.sleep(0)
            closed.set()

    replies = AgentReplyStream(emit, flush_seconds=0.02)

    async def consume() -> None:
        async with aclosing(source()) as stream, aclosing(replies.iterate(stream)) as frames:
            async for frame in frames:
                await replies.append(frame)

    execution = asyncio.create_task(consume())
    await asyncio.wait_for(reading.wait(), timeout=1)
    execution.cancel()
    with pytest.raises(asyncio.CancelledError):
        await execution
    assert closed.is_set() and writes == ["已显示"]


async def test_timer_commit_confirmation_loss_is_not_retried_and_stops_reader():
    writes: list[str] = []
    closed = asyncio.Event()

    async def emit(text: str) -> None:
        writes.append(text)
        if text == "确认丢失":
            raise RuntimeError("确认丢失")

    async def source() -> AsyncGenerator[AIMessageChunk, None]:
        try:
            yield AIMessageChunk(content="已显示")
            yield AIMessageChunk(content="确认丢失")
            await asyncio.Event().wait()
        finally:
            closed.set()

    replies = AgentReplyStream(emit, flush_seconds=0.01)
    with pytest.raises(RuntimeError, match="确认丢失"):
        async with aclosing(source()) as stream, aclosing(replies.iterate(stream)) as frames:
            async for frame in frames:
                await replies.append(frame)
    await replies.flush()
    assert writes == ["已显示", "确认丢失"] and closed.is_set()


async def test_source_exhaustion_flushes_tail_without_last_marker():
    writes: list[str] = []

    async def emit(text: str) -> None:
        writes.append(text)

    async def source() -> AsyncGenerator[AIMessageChunk, None]:
        yield AIMessageChunk(content="首段")
        yield AIMessageChunk(content="尾部")

    replies = AgentReplyStream(emit, flush_seconds=1)
    async with aclosing(source()) as stream, aclosing(replies.iterate(stream)) as frames:
        async for frame in frames:
            await replies.append(frame)
    assert writes == ["首段", "尾部"]
