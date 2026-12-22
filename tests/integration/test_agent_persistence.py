"""在真实 MySQL 验证状态恢复，测试模型只替代外部付费 API。"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, TypedDict
from uuid import uuid4

import pytest
from deepagents import create_deep_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from agent_platform.adapters.agent_runtime.memory import AgentMemoryCleaner, CleanupMemoryCommand
from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings

pytestmark = pytest.mark.integration


async def test_memory_cleanup_paginates_and_preserves_unexpired_and_other_namespaces() -> None:
    """主动清理以真实 Store 公共 API 分页，只删除本测试范围的过期记录。"""
    scope = ("cleanup-test", str(uuid4()))
    namespace = ("agent_memory", *scope, "actor")
    other = ("other-memory", *scope)
    now = datetime.now(UTC)
    async with AgentPersistenceFactory(PersistenceOptions(database_url=Settings().database_url)) as persistence:
        assert persistence.store is not None
        store = persistence.store
        expired = {"expires_at": (now - timedelta(days=1)).isoformat()}
        await store.aput(other, "untouched", expired)
        await store.aput(namespace, "old-a", expired)
        await store.aput(namespace, "valid", {"expires_at": (now + timedelta(days=1)).isoformat()})
        await store.aput(namespace, "old-b", expired)
        await store.aput(namespace, "invalid-zone", {"expires_at": "2020-01-01T00:00:00"})
        cleaner = AgentMemoryCleaner(store, scope=scope)
        cursor = 0
        deleted = 0
        for _ in range(6):
            result = await cleaner.sweep(CleanupMemoryCommand(offset=cursor, limit=2))
            deleted += result.deleted
            cursor = result.next_offset
            if result.scanned < 2:
                break
        assert deleted == 3
        assert [item.key for item in await store.asearch(namespace)] == ["valid"]
        assert await store.aget(other, "untouched") is not None
        await store.adelete(other, "untouched")
        await store.adelete(namespace, "valid")


class EchoModel(BaseChatModel):
    """真实 Deep Agents 图的确定性测试模型，不用于生产运行。"""

    @property
    def _llm_type(self) -> str:
        return "test-echo"

    def bind_tools(self, tools: Any, **kwargs: Any) -> EchoModel:
        return self

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        humans = [str(m.content) for m in messages if isinstance(m, HumanMessage)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="|".join(humans)))])


class ApprovalState(TypedDict):
    value: int
    approved: bool


async def test_checkpoint_interrupt_survives_pool_restart() -> None:
    """关闭全部连接后仍可从人工中断恢复，Store 同时保持租户 namespace 隔离。"""
    options = PersistenceOptions(database_url=Settings().database_url)
    thread = str(uuid4())
    config = {"configurable": {"thread_id": thread}}
    builder = StateGraph(ApprovalState)

    def approval(state: ApprovalState) -> dict[str, object]:
        accepted = interrupt({"value": state["value"]})
        return {"approved": bool(accepted)}

    builder.add_node("approve", approval)
    builder.add_edge(START, "approve")
    builder.add_edge("approve", END)
    async with AgentPersistenceFactory(options) as persistence:
        await persistence.setup()
        graph = builder.compile(checkpointer=persistence.checkpointer)
        result = await graph.ainvoke({"value": 7, "approved": False}, config)
        assert result["__interrupt__"]
        assert persistence.store is not None
        await persistence.store.aput(("tenant-a", thread), "preference", {"language": "zh"})
        assert await persistence.store.aget(("tenant-b", thread), "preference") is None
    async with AgentPersistenceFactory(options) as restarted:
        graph = builder.compile(checkpointer=restarted.checkpointer)
        restored = await graph.ainvoke(Command(resume=True), config)
        assert restored["approved"] is True
        assert restored["value"] == 7
        assert restarted.store is not None
        record = await restarted.store.aget(("tenant-a", thread), "preference")
        assert record is not None and record.value == {"language": "zh"}
        await restarted.store.adelete(("tenant-a", thread), "preference")
        assert restarted.checkpointer is not None
        await restarted.checkpointer.adelete_thread(thread)
        assert await restarted.checkpointer.aget_tuple(config) is None


async def test_deepagents_multiturn_uses_mysql_after_restart() -> None:
    """真实 Deep Agents SDK 在新池、新图实例中保留上一轮消息。"""
    options = PersistenceOptions(database_url=Settings().database_url)
    config = {"configurable": {"thread_id": str(uuid4())}}
    async with AgentPersistenceFactory(options) as persistence:
        await persistence.setup()
        graph = create_deep_agent(model=EchoModel(), checkpointer=persistence.checkpointer, store=persistence.store)
        first = await graph.ainvoke({"messages": [HumanMessage(content="第一轮")]}, config)
        assert first["messages"][-1].content == "第一轮"
    async with AgentPersistenceFactory(options) as restarted:
        graph = create_deep_agent(model=EchoModel(), checkpointer=restarted.checkpointer, store=restarted.store)
        second = await graph.ainvoke({"messages": [HumanMessage(content="第二轮")]}, config)
        assert second["messages"][-1].content == "第一轮|第二轮"
        assert restarted.checkpointer is not None
        await restarted.checkpointer.adelete_thread(config["configurable"]["thread_id"])


class PendingState(TypedDict):
    values: Annotated[list[str], list.__add__]


async def test_pending_writes_do_not_repeat_completed_parallel_node() -> None:
    """并行节点部分成功、部分失败，重启后成功节点输出从 pending writes 恢复。"""
    options = PersistenceOptions(database_url=Settings().database_url)
    config = {"configurable": {"thread_id": str(uuid4())}}
    calls = {"success": 0, "flaky": 0}

    def success(state: PendingState) -> dict[str, list[str]]:
        calls["success"] += 1
        return {"values": ["one"]}

    def flaky(state: PendingState) -> dict[str, list[str]]:
        calls["flaky"] += 1
        if calls["flaky"] == 1:
            raise RuntimeError("模拟短暂失败")
        return {"values": ["two"]}

    builder = StateGraph(PendingState)
    builder.add_node("success", success)
    builder.add_node("flaky", flaky)
    builder.add_edge(START, "success")
    builder.add_edge(START, "flaky")
    builder.add_edge("success", END)
    builder.add_edge("flaky", END)
    async with AgentPersistenceFactory(options) as persistence:
        await persistence.setup()
        graph = builder.compile(checkpointer=persistence.checkpointer)
        with pytest.raises(RuntimeError, match="模拟短暂失败"):
            await graph.ainvoke({"values": []}, config)
    async with AgentPersistenceFactory(options) as restarted:
        graph = builder.compile(checkpointer=restarted.checkpointer)
        result = await graph.ainvoke(None, config)
        assert sorted(result["values"]) == ["one", "two"]
        assert calls == {"success": 1, "flaky": 2}
        assert restarted.checkpointer is not None
        await restarted.checkpointer.adelete_thread(config["configurable"]["thread_id"])
