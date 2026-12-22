"""真实 SDK 图、Worker、ORM 事件和 checkpoint 验证正文发送时机。

模型传输使用可控片段和等待点，不冒充真实供应商推理性能；工具等待点后仍执行
原 RuleToolGateway 及真实 MySQL 查询。测试只使用 fixture 的随机租户。
"""

import asyncio

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field
from sqlalchemy import select
from test_agent_model_attempts import core as core
from test_agent_model_attempts import endpoint as endpoint
from test_agent_prompt_runtime import prepare
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.modules.agents.message_contracts import AgentMessagePageQuery
from agent_platform.modules.agents.models import AgentEvent
from agent_platform.modules.agents.reply_stream import AgentReplyStream
from agent_platform.modules.agents.schemas import ResumeAgentCommand, SendMessageCommand
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class PausedReplyModel(ScriptedModel):
    """每次响应首段、尾段分离，以等待点证明无需后续片段即可阅读。"""

    release_first: asyncio.Event = Field(default_factory=asyncio.Event, exclude=True)
    release_second: asyncio.Event = Field(default_factory=asyncio.Event, exclude=True)
    pause_after_tail: bool = False

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if self.pause_after_tail:
            yield ChatGenerationChunk(message=AIMessageChunk(content="首段"))
            yield ChatGenerationChunk(message=AIMessageChunk(content="等待中的余量"))
            await self.release_first.wait()
            yield ChatGenerationChunk(message=AIMessageChunk(content="末段"))
        elif not any(isinstance(message, ToolMessage) for message in messages):
            yield ChatGenerationChunk(message=AIMessageChunk(content="我先"))
            await self.release_first.wait()
            yield ChatGenerationChunk(message=AIMessageChunk(content="读取策略。"))
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {"name": "rules_list", "args": "{}", "id": "stream-short-tool", "index": 0},
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content="已读"))
            await self.release_second.wait()
            yield ChatGenerationChunk(message=AIMessageChunk(content="完成。"))


class BufferedFailureModel(ScriptedModel):
    """余量已被消费者接收后失败，以事件握手隔离模型失败与计时刷新。"""

    fail_now: asyncio.Event = Field(default_factory=asyncio.Event, exclude=True)
    closed: asyncio.Event = Field(default_factory=asyncio.Event, exclude=True)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        try:
            yield ChatGenerationChunk(message=AIMessageChunk(content="首段"))
            yield ChatGenerationChunk(message=AIMessageChunk(content="异常前余量"))
            await self.fail_now.wait()
            raise DomainError("TEST_BUFFERED_FAILURE", "模型在余量未刷新时失败")
        finally:
            await asyncio.sleep(0)
            self.closed.set()


class PausedToolOnlyModel(ScriptedModel):
    """工具请求前有公开说明，人工拒绝后合法结束且没有最终文本。"""

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if any(isinstance(message, ToolMessage) for message in messages):
            yield ChatGenerationChunk(message=AIMessageChunk(content=""))
            return
        yield ChatGenerationChunk(message=AIMessageChunk(content="准备发布候选。"))
        yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[
            {"name": "rules_publish", "args": "{}", "id": "tool-only-call", "index": 0},
        ]))


class WholeToolOnlyModel(ScriptedModel):
    """不提供流式 API，由 SDK 在模型结束时交付完整公开消息。"""

    def _reply(self, messages) -> ChatResult:
        done = any(isinstance(message, ToolMessage) for message in messages)
        reply = AIMessage(content="" if done else "准备发布候选。", tool_calls=[] if done else [
            {"name": "rules_publish", "args": {}, "id": "whole-tool-call"},
        ])
        return ChatResult(generations=[ChatGeneration(message=reply)])


@pytest.mark.parametrize("model_class", [PausedToolOnlyModel, WholeToolOnlyModel])
async def test_public_text_survives_tool_only_resume_and_next_turn_with_no_empty_bubble(environment, model_class):
    database, settings, runtime, persistence, actor = environment
    service, thread, run = await start(environment, tools=["rules.publish"])
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model_class())
    await worker.execute(run["id"])
    assert (await service.get_run(run["id"], actor))["status"] == "WAITING_APPROVAL"
    waiting = await service.message_page(thread["id"], AgentMessagePageQuery(), actor)
    assert not waiting.reply_previews and len(waiting.items) == 1
    await service.resume(run["id"], ResumeAgentCommand(decision="reject"), actor)
    await worker.execute(run["id"])
    assert (await service.get_run(run["id"], actor))["status"] == "SUCCEEDED"
    increment = await service.message_page(thread["id"], AgentMessagePageQuery(after=waiting.items[0].id), actor)
    assert increment.items == []
    assert increment.reply_previews[run["id"]].content == "准备发布候选。"
    next_run = await service.send(thread["id"], SendMessageCommand(content="开启第二轮", idempotency_key="two"), actor)
    await worker.execute(next_run["id"])
    assert (await service.get_run(next_run["id"], actor))["status"] == "SUCCEEDED"
    assert await delta_text(database, next_run["id"]) == ""
    history = await service.message_page(thread["id"], AgentMessagePageQuery(), actor)
    assert [message.role for message in history.items] == ["user", "user"]
    assert history.reply_previews == increment.reply_previews


async def delta_text(database, run_id):
    async with database.sessions() as session:
        rows = (
            await session.scalars(
                select(AgentEvent)
                .join(Run, Run.id == AgentEvent.run_id)
                .where(Run.uid == run_id, AgentEvent.type == "message.delta")
                .order_by(AgentEvent.sequence)
            )
        ).all()
        return "".join(str(row.payload["content"]) for row in rows)


async def wait_for_text(database, run_id, expected):
    # 独立 ORM 会话轮询已提交事实，不能用模型回调代替持久事件验收。
    for _ in range(200):
        if await delta_text(database, run_id) == expected:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("等待公开正文持久化超时")


async def test_short_reply_flushes_at_real_sdk_model_boundary_while_tool_waits(
    environment, monkeypatch
):
    database, settings, runtime, persistence, actor = environment
    settings.agent_reply_flush_seconds = 1
    conversations, _, accepted = await start(environment, tools=["rules.list"])
    model = PausedReplyModel()
    tool_entered, release_tool = asyncio.Event(), asyncio.Event()
    original = RuleToolGateway.run

    async def paused_tool(self, name, arguments, tool_call_id, claim, config):
        tool_entered.set()
        await release_tool.wait()
        return await original(self, name, arguments, tool_call_id, claim, config)

    monkeypatch.setattr(RuleToolGateway, "run", paused_tool)
    execution = asyncio.create_task(
        AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
            accepted["id"]
        )
    )
    try:
        await wait_for_text(database, accepted["id"], "我先")
        assert not model.release_first.is_set()
        model.release_first.set()
        await asyncio.wait_for(tool_entered.wait(), timeout=2)
        # 小于配置的1秒窗口，证明是SDK last触发，而非时间刷新或工具完成。
        async with asyncio.timeout(0.5):
            await wait_for_text(database, accepted["id"], "我先读取策略。")
        assert not release_tool.is_set() and not execution.done()
        release_tool.set()
        async with asyncio.timeout(0.5):
            await wait_for_text(database, accepted["id"], "我先读取策略。已读")
        assert not model.release_second.is_set()
    finally:
        model.release_first.set()
        release_tool.set()
        model.release_second.set()
        await asyncio.wait_for(execution, timeout=5)
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED" and result["writer_stopped"] is True
    assert result["result"]["content"] == "已读完成。"
    assert await delta_text(database, accepted["id"]) == "我先读取策略。已读完成。"


async def test_live_worker_flushes_paused_stream_and_cancellation_has_no_late_writes(environment):
    database, settings, runtime, persistence, actor = environment
    settings.agent_reply_flush_seconds = 0.05
    conversations, _, accepted = await start(environment)
    model = PausedReplyModel(pause_after_tail=True)
    execution = asyncio.create_task(
        AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
            accepted["id"]
        )
    )
    try:
        await wait_for_text(database, accepted["id"], "首段等待中的余量")
        assert not model.release_first.is_set() and not execution.done()
        await conversations.cancel(accepted["id"], actor)
        await asyncio.wait_for(execution, timeout=5)
    finally:
        model.release_first.set()
        if not execution.done():
            execution.cancel()
            await asyncio.gather(execution, return_exceptions=True)
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "CANCELLED" and result["writer_stopped"] is True
    assert await delta_text(database, accepted["id"]) == "首段等待中的余量"


async def test_timer_unknown_commit_keeps_single_persisted_tail(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    settings.agent_reply_flush_seconds = 0.02
    conversations, _, accepted = await start(environment)
    worker = AgentWorker(
        database,
        settings,
        runtime,
        persistence,
        model_override=PausedReplyModel(pause_after_tail=True),
    )
    original = worker.conversations.append_event
    delta_calls = 0

    async def lose_tail_confirmation(claim, event_type, payload):
        nonlocal delta_calls
        await original(claim, event_type, payload)
        if event_type == "message.delta":
            delta_calls += 1
            if delta_calls == 2:
                raise RuntimeError("计时刷新已提交，确认丢失")

    monkeypatch.setattr(worker.conversations, "append_event", lose_tail_confirmation)
    await asyncio.wait_for(worker.execute(accepted["id"]), timeout=5)
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["writer_stopped"] is True
    assert result["error"]["code"] == "AGENT_EXECUTION_FAILED"
    assert delta_calls == 2
    assert await delta_text(database, accepted["id"]) == "首段等待中的余量"


async def test_cancel_before_timer_flush_rejects_buffered_tail(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    settings.agent_reply_flush_seconds = 0.1
    conversations, _, accepted = await start(environment)
    model = PausedReplyModel(pause_after_tail=True)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    original = worker.conversations.append_event
    cancelled = False

    async def cancel_before_tail_append(claim, event_type, payload):
        nonlocal cancelled
        if event_type == "message.delta" and payload.get("content") == "等待中的余量":
            await conversations.cancel(accepted["id"], actor)
            cancelled = True
        await original(claim, event_type, payload)

    monkeypatch.setattr(worker.conversations, "append_event", cancel_before_tail_append)
    await asyncio.wait_for(worker.execute(accepted["id"]), timeout=5)
    result = await conversations.get_run(accepted["id"], actor)
    assert cancelled and result["status"] == "CANCELLED" and result["writer_stopped"] is True
    assert await delta_text(database, accepted["id"]) == "首段"


async def test_production_model_http_stream_persists_first_text_before_next_frame(
    environment, endpoint
):
    database, settings, runtime, persistence, actor = environment
    state, _ = endpoint
    state["first_delta"] = {"role": "assistant", "content": "供应商公开首段"}
    # 本机HTTP端点在首个SSE帧之后等待2秒，观察期间没有下一片段或响应结束。
    state["break_stream"] = True
    conversations, _, _, accepted, _, _ = await prepare(environment, endpoint, streaming=True)
    execution = asyncio.create_task(
        AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    )
    try:
        await asyncio.wait_for(state["request_started"].wait(), timeout=3)
        async with asyncio.timeout(1):
            await wait_for_text(database, accepted["id"], "供应商公开首段")
        assert not execution.done() and len(state["requests"]) == 1
        await conversations.cancel(accepted["id"], actor)
        await asyncio.wait_for(execution, timeout=5)
    finally:
        if not execution.done():
            execution.cancel()
            await asyncio.gather(execution, return_exceptions=True)
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "CANCELLED" and result["writer_stopped"] is True
    assert await delta_text(database, accepted["id"]) == "供应商公开首段"


@pytest.mark.parametrize("lose_tail_confirmation", [False, True])
async def test_model_failure_preserves_buffered_tail_and_original_error(
    environment, monkeypatch, lose_tail_confirmation
):
    database, settings, runtime, persistence, actor = environment
    settings.agent_reply_flush_seconds = 1
    conversations, _, accepted = await start(environment)
    model = BufferedFailureModel()
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    append_reply = AgentReplyStream.append
    append_event = worker.conversations.append_event
    tail_writes = 0

    async def receive_then_fail(self, message):
        await append_reply(self, message)
        if message.content == "异常前余量":
            # 只用于控制错误时点，不检查/修改缓冲内部字段；最终断言读取真实ORM事实。
            model.fail_now.set()

    async def verify_cleanup_before_tail(claim, event_type, payload):
        nonlocal tail_writes
        if event_type == "message.delta" and payload.get("content") == "异常前余量":
            assert model.closed.is_set(), "模型流退出后才能执行异常余量收尾"
            tail_writes += 1
            await append_event(claim, event_type, payload)
            if lose_tail_confirmation:
                raise RuntimeError("异常余量已提交，但确认丢失")
            return
        await append_event(claim, event_type, payload)

    monkeypatch.setattr(AgentReplyStream, "append", receive_then_fail)
    monkeypatch.setattr(worker.conversations, "append_event", verify_cleanup_before_tail)
    await asyncio.wait_for(worker.execute(accepted["id"]), timeout=5)
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["writer_stopped"] is True
    assert result["error"]["code"] == "TEST_BUFFERED_FAILURE"
    assert tail_writes == 1
    assert await delta_text(database, accepted["id"]) == "首段异常前余量"
