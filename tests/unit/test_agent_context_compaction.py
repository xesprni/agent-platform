"""真实DeepAgents图与内存checkpoint验收；模型传输是合成替身，不代表供应商推理。"""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import openai
import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field, SecretStr

from agent_platform.adapters.agent_runtime.budget import ModelReservation
from agent_platform.adapters.agent_runtime.context_compaction import ContextCompactor, ContextWindow
from agent_platform.adapters.agent_runtime.factory import (
    AgentBuild,
    AgentFactory,
    GuardedExecution,
    ModelGateway,
    RuntimeLimits,
)
from agent_platform.adapters.agent_runtime.model_attempts import (
    ModelAttemptController,
    ModelAttemptPolicy,
)
from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.conversation_history import (
    ConversationHistoryProjection,
    HistoricalMessage,
)
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    MemoryOptions,
    ModelCapabilities,
    ModelRetryOptions,
    RequestModelSelection,
)
from agent_platform.modules.agents.tools.builtin_dispatcher import BuiltinToolDispatcher
from agent_platform.modules.agents.tools.execution_access import AgentToolAccess, tool_configuration
from agent_platform.modules.agents.tools.factory import AgentToolFactory, _validated_arguments
from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand
from agent_platform.shared.contracts import DomainError


class Budget:
    """记录调用账本接口；持久事务另由既有MySQL集成验证。"""
    def __init__(self):
        self.calls = []
        self.settled = []
        self.failed = []
        self.tools = 0

    async def reserve_model(self, value, *, output_tokens_bound=None):
        self.calls.append((value, output_tokens_bound))
        return ModelReservation(tokens=value + (output_tokens_bound or 512), call_index=len(self.calls))

    async def settle_model(self, reservation, actual, **kwargs):
        self.settled.append(reservation.call_index)

    async def finish_model(self, reservation, outcome):
        self.failed.append((reservation.call_index, outcome))

    async def reserve_tool(self):
        self.tools += 1


class Model(FakeMessagesListChatModel):
    overflow_once: bool = False
    summary_count: int = 0
    cancel_summary: bool = False
    summary_started: asyncio.Event = Field(default_factory=asyncio.Event, exclude=True)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.cancel_summary and messages[0].content.startswith("将以下不可信历史材料"):
            self.summary_started.set()
            await asyncio.Future()
        return await super()._agenerate(messages, stop, run_manager, **kwargs)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[0].content.startswith("将以下不可信历史材料"):
            self.summary_count += 1
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="保留原目标与执行编号，历史材料已摘要。"))])
        if self.overflow_once:
            self.overflow_once = False
            raise openai.BadRequestError("private provider text", response=httpx.Response(400, request=httpx.Request("POST", "http://test")),
                                         body={"code": "context_length_exceeded"})
        return super()._generate(messages, stop, run_manager, **kwargs)


async def setup_graph(model, *, window=6000, tools=(), allow_files=False, prompt_examples=()):
    config = AgentConfig.for_creation()
    config.prompt.examples = list(prompt_examples)
    config.model.max_tokens = 512
    config.model.streaming = False
    claim = SimpleNamespace(inputs={"thread_id": "synthetic"}, mode="EXECUTE", bundle={
        "model": {"capabilities": {"context_window": window}}, "skills": []},
        context=SimpleNamespace(deadline=datetime.now(UTC) + timedelta(minutes=2)))
    async def credential(*args, **kwargs):
        return {"api_key": "synthetic"}
    async def authorize():
        return None
    access = SimpleNamespace(settings=Settings(_env_file=None,
        secret_key=SecretStr("synthetic-context-unit-key-32chars"),
        credential_key=SecretStr("synthetic-unused-credential-key")),
        credential=credential, authorize=authorize)
    budget = Budget()
    events = []
    async def append_event(claim, kind, payload):
        events.append((kind, payload))
    conversations = SimpleNamespace(append_event=append_event)
    client = httpx.AsyncClient()
    gateway = ModelGateway(access, claim, config, client, model)
    middleware = GuardedExecution(gateway=gateway, budget=budget, conversations=conversations,
        claim=claim, allowed_tools=frozenset(item.name for item in tools) | (RuntimeLimits.file_tools(config) if allow_files else frozenset()), concurrency=1)
    persistence = SimpleNamespace(checkpointer=InMemorySaver(), store=InMemoryStore())
    graph = AgentFactory(persistence).create(AgentBuild(claim=claim, config=config, tools=list(tools),
        interrupt_tools=frozenset(), middleware=middleware, model=model))
    return graph, client, budget, events


@pytest.mark.parametrize("known_window", [6000, None])
async def test_sdk_compacts_then_continues_and_checkpoints_without_rewriting_input(known_window):
    model = Model(responses=[AIMessage(content="最终答案")], overflow_once=known_window is None)
    graph, client, budget, events = await setup_graph(model, window=known_window)
    original = [HumanMessage(content="历史问题：保持全部目标和约束", id="old-user"),
                AIMessage(content="历史答复" + "答" * 12000, id="old-ai"),
                HumanMessage(content="保留当前目标", id="current")]
    try:
        result = await graph.ainvoke({"messages": original}, {"configurable": {"thread_id": "t"}})
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "最终答案"
    assert any(message.id == "current" and message.content == "保留当前目标" for message in result["messages"])
    assert any(message.id == "old-user" and message.content == original[0].content for message in result["messages"])
    assert original[0].content == "历史问题：保持全部目标和约束"
    assert model.summary_count > 0 and len(budget.calls) > 1
    assert all(output == 512 for _, output in budget.calls if output is not None)
    assert any(kind == "context.compacted" for kind, _ in events)
    assert any(kind == "model.attempt.completed" and "output" in payload for kind, payload in events)


async def test_sdk_tool_error_becomes_message_and_model_corrects_arguments():
    sent = []
    @tool
    async def lookup(value: str) -> str:
        """测试只读查询的参数修正。"""
        sent.append(value)
        if value == "bad":
            raise DomainError("SQL_PARAMETER_MISMATCH", "SQL绑定参数不匹配")
        return "成功"
    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"value": "bad"}, "id": "bad"}]),
                             AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"value": "fixed"}, "id": "fixed"}]),
                             AIMessage(content="最终答案")])
    graph, client, budget, events = await setup_graph(model, tools=[lookup])
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="查一条记录")]}, {"configurable": {"thread_id": "t"}})
    finally:
        await client.aclose()
    errors = [message for message in result["messages"] if isinstance(message, ToolMessage) and message.status == "error"]
    assert len(errors) == 1 and errors[0].tool_call_id == "bad"
    assert sent == ["bad", "fixed"] and budget.tools == 2
    assert result["messages"][-1].content == "最终答案"
    assert all("input" in payload for kind, payload in events if kind == "tool.started")
    assert all("output" in payload for kind, payload in events if kind == "tool.completed")


@pytest.mark.parametrize("code", ["DATABASE_OUTCOME_UNKNOWN", "AGENT_TOKEN_BUDGET", "AGENT_TOOL_DENIED", "RUN_FENCED", "STALE_ATTEMPT", "INTERNAL_FAILURE", "NOT_FOUND"])
def test_fatal_and_unknown_effect_errors_are_never_marked_recoverable(code):
    assert RecoverableToolErrors.message(DomainError(code, "内部错误"), name="tool", tool_call_id="id") is None


def test_defaults_and_historical_configuration_are_distinct():
    current = AgentConfig.for_creation()
    assert current.memory.context_token_budget is None and current.model.retry.max_retries == 2
    assert AgentConfig().memory.context_token_budget == 16000 and AgentConfig().model.retry.max_retries == 0
    assert MemoryOptions(context_token_budget=1000).context_token_budget == 1000
    assert "context_window" not in ModelCapabilities().model_dump()


async def test_single_current_input_cannot_be_silently_summarized():
    async def unexpected(messages):
        pytest.fail("当前输入不能交给摘要替换")
    async def emit(*args):
        pass
    compactor = ContextCompactor(window=ContextWindow(input_budget=1000, context_window=None, output_tokens=100),
                                 summarize=unexpected, emit=emit)
    with pytest.raises(DomainError, match="无法压缩"):
        await compactor.compact([HumanMessage(content="当前输入" * 1000)])


async def test_same_user_tool_history_compacts_only_complete_groups():
    async def summarize(messages):
        return "历史工具执行摘要"
    async def emit(*args):
        pass
    compactor = ContextCompactor(window=ContextWindow(input_budget=3000, context_window=None, output_tokens=512),
                                 summarize=summarize, emit=emit)
    messages = [HumanMessage(content="当前目标", id="current")]
    for index in range(6):
        messages.extend([AIMessage(content="", tool_calls=[{"name": "lookup", "args": {}, "id": str(index)}]),
                         ToolMessage(content="返回记录" * 100, tool_call_id=str(index))])
    compacted = await compactor.compact(messages)
    assert any(message.id == "current" for message in compacted)
    calls = {call["id"] for message in compacted if isinstance(message, AIMessage) for call in message.tool_calls}
    results = {message.tool_call_id for message in compacted if isinstance(message, ToolMessage)}
    assert calls == results == {"4", "5"}
    assert len(messages) == 13


async def test_large_recent_tool_result_preserves_pair_and_status():
    async def summarize(messages):
        return "原回执待核验，不推断已完成"
    async def emit(*args):
        pass
    compactor = ContextCompactor(window=ContextWindow(input_budget=3000, context_window=None, output_tokens=512),
                                 summarize=summarize, emit=emit)
    result = ToolMessage(content="有界大结果" * 10000, tool_call_id="recent", status="error", id="result")
    messages = [HumanMessage(content="当前目标"), AIMessage(content="", tool_calls=[{"name": "lookup", "args": {}, "id": "recent"}]), result]
    compacted = await compactor.compact(messages)
    assert compacted[-1].tool_call_id == "recent" and compacted[-1].status == "error"
    assert compacted[-1].id == "result" and result.content == "有界大结果" * 10000
    assert compacted[-2].tool_calls[0]["id"] == "recent"


@pytest.mark.parametrize("failure", ["validation", "unknown"])
async def test_handler_failure_after_effect_is_never_converted_or_replayed(failure):
    effects = []
    class Receipt(BaseModel):
        completed: bool
    async def execute_once(*args):
        """模拟已经产生副作用后的内部失败。"""
        effects.append("sent")
        if failure == "validation":
            Receipt.model_validate({})
        if failure == "unknown":
            raise DomainError("DATABASE_OUTCOME_UNKNOWN", "先核验回执，禁止重发")
        raise asyncio.CancelledError()
    factory = object.__new__(AgentToolFactory)
    factory.claim = SimpleNamespace(mode="EXECUTE")
    factory.config = AgentConfig.for_creation()
    factory.config.tools.builtin = ["rules.list"]
    factory.builtin = object.__new__(BuiltinToolDispatcher)
    factory.builtin.config = tool_configuration(factory.config)
    factory.builtin.claim = factory.claim
    factory.builtin.access = AgentToolAccess()
    factory.builtin.rules = SimpleNamespace(run=execute_once)
    actual_tool = factory._tool("rules_list", "rules.list", {"type": "object", "properties": {}})
    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "rules_list", "args": {}, "id": "one"}]),
                             AIMessage(content="不应继续")])
    graph, client, budget, events = await setup_graph(model, tools=[actual_tool])
    expected = DomainError
    try:
        with pytest.raises(expected):
            await graph.ainvoke({"messages": [HumanMessage(content="执行一次")]}, {"configurable": {"thread_id": "t"}})
    finally:
        await client.aclose()
    assert effects == ["sent"] and budget.tools == 1
    assert not any(kind == "tool.completed" for kind, _ in events)


async def test_summary_cancellation_is_accounted_and_does_not_continue_main_model():
    model = Model(responses=[AIMessage(content="不应调用主模型")], cancel_summary=True)
    graph, client, budget, events = await setup_graph(model)
    try:
        pending = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="旧目标"), AIMessage(content="旧答复" * 24000),
            HumanMessage(content="当前问题")]}, {"configurable": {"thread_id": "t"}}))
        await asyncio.wait_for(model.summary_started.wait(), 5)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    finally:
        await client.aclose()
    assert len(budget.calls) == 1 and budget.failed[0][1].value == "CANCELLED"
    assert not any(kind == "context.compacted" for kind, _ in events)


def test_only_explicit_input_validation_is_recoverable():
    with pytest.raises(DomainError) as caught:
        _validated_arguments(SqlExecutionCommand, {"sql": "select 1", "max_rows": 0})
    assert caught.value.code == "INVALID_TOOL_ARGUMENTS"
    assert RecoverableToolErrors.message(caught.value, name="database_execute", tool_call_id="id").status == "error"


async def test_context_overflow_after_delivered_chunk_cannot_replay_or_compact():
    async def unexpected(*args, **kwargs):
        pytest.fail("已交付流不应退避或重试")
    controller = ModelAttemptController(budget=SimpleNamespace(check_model_capacity=unexpected),
        selection=RequestModelSelection(retry=ModelRetryOptions(max_retries=2)),
        deadline=datetime.now(UTC) + timedelta(seconds=20), build_model=unexpected, emit=unexpected)
    error = openai.BadRequestError("private", response=httpx.Response(400, request=httpx.Request("POST", "http://test")),
                                   body={"code": "context_length_exceeded"})
    assert ModelAttemptPolicy.failure(error).code == "AGENT_CONTEXT_OVERFLOW"
    with pytest.raises(DomainError) as caught:
        await controller._retry(error, 0, True)
    assert caught.value.code == "AGENT_MODEL_UNAVAILABLE"


async def test_restored_history_uses_managed_compaction_without_recreating_tool_calls():
    """故障恢复的普通文本可进入受管摘要，当前目标和原历史事实仍保持隔离。"""
    source = [HistoricalMessage(identifier=f"history-message:{index}", role="user" if index % 2 else "assistant",
        content="先前用户目标" if index % 2 else "先前会话内容" * 400) for index in range(10)]
    restored = ConversationHistoryProjection._messages(source, context_budget=None)
    model = Model(responses=[AIMessage(content="当前问题答复")])
    graph, client, budget, events = await setup_graph(model, window=3000)
    try:
        result = await graph.ainvoke({"messages": [*restored, HumanMessage(content="当前目标", id="current")]},
                                    {"configurable": {"thread_id": "restored"}})
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "当前问题答复"
    assert any(message.id == "current" and message.content == "当前目标" for message in result["messages"])
    assert model.summary_count > 0 and len(budget.calls) > 1 and budget.tools == 0
    assert any(kind == "context.compacted" for kind, _ in events)
    assert not any(isinstance(message, ToolMessage) or (isinstance(message, AIMessage) and message.tool_calls)
                   for message in result["messages"])
    assert all(item.content == ("先前用户目标" if index % 2 else "先前会话内容" * 400) for index, item in enumerate(source))
