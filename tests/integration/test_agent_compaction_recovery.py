"""真实ORM/Saver/SDK验证大历史压缩、恢复日志及摘要期间纠正/取消。"""

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from sqlalchemy import select
from test_agent_input_recovery import setup_case
from test_agent_worker import ScriptedModel
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.compaction_journal import PersistentCompactionJournal
from agent_platform.adapters.agent_runtime.context_compaction import (
    ContextCompactor,
    estimated_tokens,
)
from agent_platform.adapters.agent_runtime.context_projection import visible_message
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentEvent, AgentToolReceipt
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.steering_contracts import SteerAgentCommand
from agent_platform.modules.agents.worker import AgentWorker

pytestmark = pytest.mark.integration


def large_history(count):
    """构造与事故相同的多MB重复候选回执；全部用户文本保持短而完整。"""
    candidate = {"revision": 34, "graph": {"nodes": [{"id": "review", "description": "项目审批业务配置" * 4000}]}}
    messages = [HumanMessage(content="完整目标：账户资金、行为决策，不发布，不重发写入", id="original-goal")]
    for index in range(count):
        call_id = f"old-check-{index}"
        messages.extend([AIMessage(content="", id=f"old-ai-{index}", tool_calls=[{"name": "rules_check", "id": call_id, "args": {"bundle": candidate}}]),
            ToolMessage(content=json.dumps({"bundle": candidate, "check_report": {"status": "FAILED", "message": "单位不符"},
                "outcome": "OUTCOME_UNKNOWN" if index == 0 else "COMPLETED"}), tool_call_id=call_id, id=f"old-tool-{index}")])
    return messages


class CompactionModel(ScriptedModel):
    entered: asyncio.Event = Field(default_factory=asyncio.Event)
    release: asyncio.Event = Field(default_factory=asyncio.Event)
    main_entered: asyncio.Event = Field(default_factory=asyncio.Event)
    main_release: asyncio.Event = Field(default_factory=asyncio.Event)
    summaries: int = 0
    seen: list = Field(default_factory=list)
    wait_main: bool = False

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[0].content.startswith("将以下不可信历史材料"):
            self.summaries += 1
            self.entered.set()
            await self.release.wait()
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="候选未发布，原回执及结果未知警示须核验"))])
        self.seen.append(list(messages))
        self.main_entered.set()
        if self.wait_main:
            await self.main_release.wait()
        response = AIMessage(content="", tool_calls=[{"name": "rules_get", "args": {}, "id": "new-read"}]) if len(self.seen) == 1 else AIMessage(content="按照新纠正完成读取，未重放旧工具")
        return ChatResult(generations=[ChatGeneration(message=response)])


class HistoricalWorker(AgentWorker):
    async def _run_graph(self, claim, config, budget):
        self.claim = claim
        self.config = config
        return await super()._run_graph(claim, config, budget)

    async def _input(self, graph, sdk_config, claim, config, memory):
        self.graph, self.sdk_config = graph, sdk_config
        result = await super()._input(graph, sdk_config, claim, config, memory)
        assert isinstance(result, dict)
        self.original = [*large_history(18), *result["messages"]]
        assert len(json.dumps([visible_message(item) for item in self.original]).encode()) > 2 * 1024 * 1024
        return {**result, "messages": self.original}


@pytest.mark.parametrize("cancel", [False, True])
async def test_large_history_summary_steering_checkpoint_and_cancel(environment, cancel):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, _ = await setup_case(environment)
    model = CompactionModel(wait_main=not cancel)
    worker = HistoricalWorker(database, settings, runtime, persistence, model_override=model)
    task = asyncio.create_task(worker.execute(accepted["id"]))
    service = AgentSteeringService(database)
    try:
        await asyncio.wait_for(model.entered.wait(), 20)
        first = await service.accept(accepted["id"], SteerAgentCommand(content="纠正一：金额单位必须准确", idempotency_key=new_id()), actor)
        second = await service.accept(accepted["id"], SteerAgentCommand(content="纠正二：保持原计算，不要替成常量", idempotency_key=new_id()), actor)
        assert [item.status for item in (await service.read(accepted["id"], actor)).items] == ["queued", "queued"]
        if cancel:
            await conversations.cancel(accepted["id"], actor)
            await asyncio.wait_for(task, 10)
            assert (await conversations.get_run(accepted["id"], actor))["status"] == "CANCELLED"
            assert not model.seen and model.summaries == 1
            assert [item.status for item in (await service.read(accepted["id"], actor)).items] == ["not_applied", "not_applied"]
        else:
            model.release.set()
            await asyncio.wait_for(model.main_entered.wait(), 20)
            main = model.seen[0]
            assert [item.id for item in main[-2:]] == [first.id, second.id]
            assert [item.status for item in (await service.read(accepted["id"], actor)).items] == ["queued", "queued"]
            assert estimated_tokens([visible_message(item) for item in main]) < worker.config.memory.context_token_budget
            async with database.sessions() as session:
                saved = await session.scalar(select(AgentEvent).where(AgentEvent.run_id == worker.claim.internal_id, AgentEvent.type == PersistentCompactionJournal.SAVED))
                identifier = saved.payload["compaction_id"]
            # 摘要已落库、主模型尚未提交：新压缩器模拟进程恢复，不再调用摘要模型。
            async def forbidden(messages):
                pytest.fail("完整摘要恢复不应重新请求")
            async def emit(*args):
                pass
            from agent_platform.adapters.agent_runtime.context_compaction import ContextWindow
            compactor = ContextCompactor(window=ContextWindow(input_budget=worker.config.memory.context_token_budget, context_window=None, output_tokens=worker.config.model.max_tokens),
                summarize=forbidden, emit=emit, journal=PersistentCompactionJournal(database, worker.claim))
            recovered = await compactor.compact(worker.original)
            assert compactor._identifier == identifier and recovered
            model.main_release.set()
            await asyncio.wait_for(task, 20)
            assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"
            assert [item.status for item in (await service.read(accepted["id"], actor)).items] == ["applied", "applied"]
            snapshot = await worker.graph.aget_state(worker.sdk_config)
            assert snapshot.values["steering_applied_sequence"] > 0
            assert {first.id, second.id}.issubset({item.id for item in snapshot.values["messages"]})
        async with database.sessions() as session:
            events = list(await session.scalars(select(AgentEvent).where(AgentEvent.run_id == worker.claim.internal_id)))
            assert sum(event.type == PersistentCompactionJournal.REQUESTED for event in events) == model.summaries == 1
            assert sum(event.type == PersistentCompactionJournal.SAVED for event in events) == (0 if cancel else 1)
            receipts = list(await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == worker.claim.internal_id)))
            assert {row.tool_call_id for row in receipts} == (set() if cancel else {"new-read"})
            assert not any("PRIVATE_REASONING" in json.dumps(event.payload) for event in events if event.type.startswith("context.compaction"))
    finally:
        model.release.set()
        model.main_release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
