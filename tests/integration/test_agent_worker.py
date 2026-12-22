"""真实 MySQL/DeepAgents Worker 集成；仅替换外部模型网络传输。"""
import asyncio
from collections.abc import Sequence
from typing import Any

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from runtime_fixtures import extension_by_uid
from sqlalchemy import select

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ResumeAgentCommand,
    SendMessageCommand,
    ThreadListQuery,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class ScriptedModel(BaseChatModel):
    """确定性模型传输；真实图仍执行工具、预算、事件和 checkpoint。"""

    action: str = ""
    waiting: bool = False
    shown_tools: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "worker-test"

    def bind_tools(self, tools: Sequence, **kwargs: Any):
        self.shown_tools = [tool.name if hasattr(tool, "name") else tool.get("name", "") for tool in tools]
        return self

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        if self.action and not any(isinstance(message, ToolMessage) for message in messages):
            arguments = {"change_id": "not-approved"} if self.action == "rules_publish" else {}
            message = AIMessage(content="", tool_calls=[{"name": self.action, "args": arguments, "id": "sdk-trusted-call"}],
                                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        else:
            message = AIMessage(content=" | ".join(str(item.content) for item in messages if isinstance(item, HumanMessage)),
                                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._reply(messages)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.waiting:
            await asyncio.sleep(30)
        return self._reply(messages)


@pytest.fixture
async def environment():
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)).open()
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"worker-test-{new_id()}", username="worker-test", permissions=frozenset(item.value for item in Permission)))
    yield database, settings, runtime, persistence, actor
    await runtime.close()
    await persistence.close()
    await database.close()


async def start(environment, *, tools=None, memory=True, cross_thread=False, calls=20, timeout_seconds=120, output_schema=None, content="第一轮"):
    database, settings, runtime, persistence, actor = environment
    async with database.sessions() as session:
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="模型传输替身", base_url="https://model.invalid/v1", model_ids=["fake"],
            credential=ModelCredential(api_key="test-secret"),
            capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=False, top_p=False)), actor)
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id="fake"))
        config.tools.builtin = tools or []
        config.memory.enabled = memory
        config.memory.cross_thread = cross_thread
        config.prompt.output_schema = output_schema
        config.prompt.output_mode = "json_schema" if output_schema is not None else "text"
        config.execution.max_model_calls = calls
        config.execution.timeout_seconds = timeout_seconds
        config.execution.max_tokens = 200000
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="执行测试", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content=content, idempotency_key="first"), actor)
    return conversations, thread, accepted


async def test_real_worker_tools_and_multiturn_checkpoint(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, tools=["rules.list"])
    model = ScriptedModel(action="rules_list")
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    await worker.execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "SUCCEEDED", run
    assert run["writer_stopped"] is True
    assert "task" not in model.shown_tools and "execute" not in model.shown_tools
    async with database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()))
        assert receipt.tool_call_id == "sdk-trusted-call"
        assert receipt.result == {"items": [], "total": 0}
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.model_calls == 2 and extension.tool_calls == 1 and extension.tokens_reserved == 30
    second = await conversations.send(thread["id"], SendMessageCommand(content="第二轮", idempotency_key="second"), actor)
    await worker.execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert "第一轮" in result["result"]["content"] and "第二轮" in result["result"]["content"]


async def test_memory_disabled_does_not_reuse_messages(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, memory=False)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel())
    await worker.execute(accepted["id"])
    second = await conversations.send(thread["id"], SendMessageCommand(content="只有新一轮", idempotency_key="second"), actor)
    await worker.execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert result["result"]["content"] == "只有新一轮"


async def test_publish_interrupt_and_rejection_keep_persistent_budget(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, tools=["rules.publish"])
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action="rules_publish"))
    await worker.execute(accepted["id"])
    paused = await conversations.get_run(accepted["id"], actor)
    assert paused["status"] == "WAITING_APPROVAL", paused
    assert paused["writer_stopped"] is True
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="reject"), actor)
    await worker.execute(accepted["id"])
    finished = await conversations.get_run(accepted["id"], actor)
    assert finished["status"] == "SUCCEEDED", finished
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.model_calls == 2 and extension.tokens_reserved == 30
        assert extension.execution_seconds > 0
        assert await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery())) is None


async def test_model_budget_and_hidden_tool_are_enforced(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, tools=["rules.list"], calls=1)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action="rules_list")).execute(accepted["id"])
    failed = await conversations.get_run(accepted["id"], actor)
    assert failed["status"] == "FAILED" and failed["error"]["code"] == "AGENT_MODEL_BUDGET", failed
    conversations, _, accepted = await start(environment)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action="task")).execute(accepted["id"])
    denied = await conversations.get_run(accepted["id"], actor)
    assert denied["status"] == "FAILED" and denied["error"]["code"] == "AGENT_TOOL_DENIED", denied


@pytest.mark.parametrize("timeout_seconds", [None, 120])
async def test_cancel_waits_for_graph_exit_and_allows_next_turn(environment, timeout_seconds):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, timeout_seconds=timeout_seconds)
    execution = asyncio.create_task(AgentWorker(database, settings, runtime, persistence,
        model_override=ScriptedModel(waiting=True)).execute(accepted["id"]))
    for _ in range(100):
        async with database.sessions() as session:
            extension = await extension_by_uid(session, accepted["id"])
            if extension.model_calls:
                break
        await asyncio.sleep(0.02)
    await conversations.cancel(accepted["id"], actor)
    await asyncio.wait_for(execution, timeout=5)
    stopped = await conversations.get_run(accepted["id"], actor)
    assert stopped["status"] == "CANCELLED" and stopped["writer_stopped"] is True
    next_run = await conversations.send(thread["id"], SendMessageCommand(content="取消后新消息", idempotency_key="next"), actor)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(next_run["id"])
    recovered = await conversations.get_run(next_run["id"], actor)
    assert recovered["status"] == "SUCCEEDED" and "取消后新消息" in recovered["result"]["content"], recovered


async def test_deadline_reaches_real_terminal_state(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, timeout_seconds=1)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(waiting=True)).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "TIMED_OUT" and result["writer_stopped"] is True, result


async def test_cross_thread_memory_uses_store_and_actor_scope(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, first = await start(environment, cross_thread=True)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel())
    await worker.execute(first["id"])
    second_thread = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    second = await conversations.send(second_thread["id"], SendMessageCommand(content="新会话", idempotency_key="next"), actor)
    await worker.execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED" and "第一轮" in result["result"]["content"], result
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="other-worker", permissions=actor.permissions))
    other_thread = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), other)
    other_run = await conversations.send(other_thread["id"], SendMessageCommand(content="另一个用户", idempotency_key="other"), other)
    await worker.execute(other_run["id"])
    private = await conversations.get_run(other_run["id"], other)
    assert private["status"] == "SUCCEEDED" and private["result"]["content"] == "另一个用户", private


async def test_revoked_model_connection_fails_before_model_call(environment):
    from agent_platform.modules.agents.models import AgentAsset
    from agent_platform.modules.runs.models import Run
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment)
    async with database.sessions.begin() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        model = await session.scalar(select(AgentAsset).where(AgentAsset.uid == run.bundle["model"]["id"]))
        model.enabled = False
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "ASSET_DISABLED", result
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.model_calls == 0


@pytest.mark.parametrize("content,expected", [(' {"decision":"review"}', "SUCCEEDED"), (' {"wrong":"field"}', "FAILED")])
async def test_structured_output_schema_is_enforced_by_real_graph(environment, content, expected):
    database, settings, runtime, persistence, actor = environment
    schema = {"type": "object", "properties": {"decision": {"type": "string", "enum": ["review"]}},
              "required": ["decision"], "additionalProperties": False}
    conversations, _, accepted = await start(environment, output_schema=schema, content=content)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == expected, result
    if expected == "SUCCEEDED":
        assert result["result"] == {"output": {"decision": "review"}}


class PartialFailureModel(ScriptedModel):
    """输出短片段后按开关失败；关闭模型失败时可测试持久事件的失败。"""

    fail_after_chunk: bool = True

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        yield ChatGenerationChunk(message=AIMessageChunk(content="失败前已生成的片段"))
        if self.fail_after_chunk:
            raise DomainError("TEST_PARTIAL_FAILURE", "确定性流式失败")

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        raise DomainError("TEST_PARTIAL_FAILURE", "确定性流式失败")


class HistoryObservingModel(ScriptedModel):
    """只观察模型真正收到的消息结构，不读取或恢复旧图任务。"""

    received: list[BaseMessage] = []

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.received = messages
        return super()._reply(messages)


async def test_failure_keeps_text_context_partial_output_and_latest_run_after_remount(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, first = await start(environment, content="第一轮标记青叶", tools=["rules.list"])
    assert thread["latest_run_id"] is None
    await AgentWorker(database, settings, runtime, persistence,
                      model_override=ScriptedModel(action="rules_list")).execute(first["id"])
    second = await conversations.send(thread["id"], SendMessageCommand(
        content="第二轮失败输入", idempotency_key="partial-failure"), actor)
    await AgentWorker(database, settings, runtime, persistence,
                      model_override=PartialFailureModel()).execute(second["id"])
    failed = await conversations.get_run(second["id"], actor)
    assert failed["status"] == "FAILED" and failed["error"]["code"] == "TEST_PARTIAL_FAILURE", failed
    listing = await conversations.list(ThreadListQuery(thread_id=thread["id"]), actor)
    assert listing["items"][0]["active_run_id"] is None
    assert listing["items"][0]["latest_run_id"] == second["id"]
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id,
        username=f"history-observer-{new_id()}", permissions=actor.permissions))
    assert (await conversations.list(ThreadListQuery(thread_id=thread["id"]), other))["items"] == []
    async with database.sessions() as session:
        partial = (await session.scalars(select(AgentEvent).join(Run, Run.id == AgentEvent.run_id)
            .where(Run.uid == second["id"], AgentEvent.type == "message.delta"))).all()
        assert "失败前已生成的片段" in "".join(str(event.payload["content"]) for event in partial)
        previous_extension = await extension_by_uid(session, second["id"])
        failed_checkpoint = previous_extension.checkpoint_id
    # 原SQL结果只作为已持久历史读取，不执行任何外部SQL；未知结果正文不能进入新上下文。
    from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
    from agent_platform.modules.connections.execution_schemas import ExecutionReceiptStatus
    from agent_platform.modules.connections.models import Connection
    async with database.sessions.begin() as session:
        failed_row = await session.scalar(select(Run).where(Run.uid == second["id"]))
        source = Connection(tenant_id=actor.tenant_id, name="只读历史投影源", kind="sql")
        session.add(source)
        await session.flush()
        for call_id, status, result in [
            ("historical-sql-known", ExecutionReceiptStatus.COMPLETED,
             {"rows": [{"previous_score": 73}], "completion_state": "completed"}),
            ("historical-sql-unknown", ExecutionReceiptStatus.OUTCOME_UNKNOWN,
             {"private_unconfirmed_output": "不应采用"}),
            ("historical-sql-pending", ExecutionReceiptStatus.PENDING,
             {"private_unconfirmed_output": "未确认内容"}),
        ]:
            session.add(DatabaseExecutionReceipt(tenant_id=actor.tenant_id, actor_id=actor.internal_id,
                run_id=failed_row.id, tool_call_id=call_id, input_digest="a" * 64,
                effect_digest="b" * 64, attempt=1, attempt_token="historical-token",
                connection_id=source.id, connection_revision=1, status=status, result=result))
    model = HistoryObservingModel()
    worker = AgentWorker(database, settings, runtime, persistence, model_override=model)
    third = await conversations.send(thread["id"], SendMessageCommand(
        content="第三轮继续", idempotency_key="after-failure"), actor)
    await worker.execute(third["id"])
    completed = await conversations.get_run(third["id"], actor)
    assert completed["status"] == "SUCCEEDED", completed
    assert all(text in completed["result"]["content"] for text in ["第一轮标记青叶", "第二轮失败输入", "第三轮继续"])
    failure_notices = [message for message in model.received if message.id == "history-run:" + second["id"]]
    assert len(failure_notices) == 1
    assert "未完成" in str(failure_notices[0].content) and "失败前已生成的片段" in str(failure_notices[0].content)
    assert not any(isinstance(message, ToolMessage) or (isinstance(message, AIMessage) and message.tool_calls)
                   for message in model.received)
    historical_text = "\n".join(str(message.content) for message in model.received)
    assert "previous_score" in historical_text and "73" in historical_text
    assert "historical-sql-unknown" in historical_text and "结果未知" in historical_text
    assert "historical-sql-pending" in historical_text
    assert "private_unconfirmed_output" not in historical_text
    assert "历史工具回执" in historical_text and "items" in historical_text
    history_ids = [message.id for message in model.received if (message.id or "").startswith("history-message:")]
    async with database.sessions() as session:
        current_extension = await extension_by_uid(session, third["id"])
        assert current_extension.checkpoint_id != failed_checkpoint
    fourth = await conversations.send(thread["id"], SendMessageCommand(
        content="第四轮正常继续", idempotency_key="existing-checkpoint"), actor)
    await worker.execute(fourth["id"])
    assert (await conversations.get_run(fourth["id"], actor))["status"] == "SUCCEEDED"
    assert all(sum(message.id == identifier for message in model.received) == 1 for identifier in history_ids)


async def test_memory_disabled_failure_does_not_restore_history(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, first = await start(environment, memory=False, content="不应继承的失败输入")
    await AgentWorker(database, settings, runtime, persistence,
                      model_override=PartialFailureModel()).execute(first["id"])
    next_run = await conversations.send(thread["id"], SendMessageCommand(
        content="仅当前输入", idempotency_key="memory-off-next"), actor)
    model = HistoryObservingModel()
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(next_run["id"])
    result = await conversations.get_run(next_run["id"], actor)
    assert result["status"] == "SUCCEEDED" and result["result"]["content"] == "仅当前输入", result
    assert not any((message.id or "").startswith("history-") for message in model.received)


async def test_partial_event_unknown_commit_is_not_appended_again(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment, content="提交确认丢失时的部分输出")
    worker = AgentWorker(database, settings, runtime, persistence,
                         model_override=PartialFailureModel(fail_after_chunk=False))
    append = worker.conversations.append_event
    delta_calls = 0

    async def lose_delta_confirmation(claim, event_type, payload):
        nonlocal delta_calls
        await append(claim, event_type, payload)
        if event_type == "message.delta":
            delta_calls += 1
            raise RuntimeError("测试模拟已提交事件的响应丢失")

    monkeypatch.setattr(worker.conversations, "append_event", lose_delta_confirmation)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "AGENT_EXECUTION_FAILED"
    assert delta_calls == 1
    async with database.sessions() as session:
        events = (await session.scalars(select(AgentEvent).join(Run, Run.id == AgentEvent.run_id)
            .where(Run.uid == accepted["id"], AgentEvent.type == "message.delta"))).all()
        assert len(events) == 1 and events[0].payload["content"] == "失败前已生成的片段"
