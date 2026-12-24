"""多MB候选历史、物理请求上界和风险锚点使用真实SDK验证。"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from test_agent_context_compaction import Model, setup_graph

from agent_platform.adapters.agent_runtime.context_compaction import (
    CompactionRecord,
    ContextCompactor,
    ContextLimits,
    ContextWindow,
    estimated_tokens,
)
from agent_platform.adapters.agent_runtime.context_projection import visible_message
from agent_platform.shared.contracts import DomainError


def large_history(count=18):
    candidate = {"graph": {"nodes": [{"id": "review", "description": "完整业务候选" * 18000}]}, "revision": 34}
    result = [HumanMessage(content="原始目标：账户资金和行为决策，不发布不重发SQL", id="original-goal")]
    for index in range(count):
        call = f"saved-{index}"
        result.extend([
            AIMessage(content="", id=f"ai-{index}", tool_calls=[{"name": "rules_check", "id": call, "args": {"bundle": candidate}}],
                additional_kwargs={"reasoning_content": "PRIVATE_REASONING", "tool_calls": [{"huge": "RAW_ARGS" * 50000}]}, response_metadata={"internal": "PRIVATE_PROVIDER"}),
            ToolMessage(content=json.dumps({"bundle": candidate, "check_report": {"status": "FAILED", "message": "缺少单位"}, "outcome": "OUTCOME_UNKNOWN" if index == 0 else "COMPLETED"}),
                tool_call_id=call, id=f"tool-{index}", artifact={"private": "PRIVATE_ARTIFACT" * 1000}),
        ])
    return result


class MemoryJournal:
    def __init__(self):
        self.records = {}

    async def load(self, identifier):
        return self.records.get(identifier, CompactionRecord())

    async def reserve(self, identifier):
        record = await self.load(identifier)
        assert record.requests < ContextLimits.MAX_SUMMARY_REQUESTS
        self.records[identifier] = CompactionRecord(requests=record.requests + 1)
        return record.requests + 1

    async def complete(self, identifier, summary):
        self.records[identifier] = CompactionRecord(requests=self.records[identifier].requests, summary=summary)


async def test_multimegabyte_real_sdk_history_compacts_once_then_tools_continue():
    effects = []
    @tool
    async def lookup(value: str) -> str:
        """新的只读验证工具。"""
        effects.append(value)
        return "查询完成"
    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "lookup", "id": "new-call", "args": {"value": "new"}}]), AIMessage(content="完整答复")])
    graph, client, budget, events = await setup_graph(model, window=20000, tools=[lookup])
    original = large_history()
    try:
        result = await graph.ainvoke({"messages": original}, {"configurable": {"thread_id": "large-history"}}, durability="sync")
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "完整答复"
    assert model.summary_count == 1 and effects == ["new"]
    visible = json.dumps([visible_message(item) for item in result["messages"]])
    assert "OUTCOME_UNKNOWN" in visible and "saved-0" in visible
    assert "PRIVATE_REASONING" not in visible and "RAW_ARGS" not in visible and "PRIVATE_PROVIDER" not in visible and "PRIVATE_ARTIFACT" not in visible
    assert result["messages"][0].content == original[0].content
    assert any(kind == "context.compaction.completed" for kind, _ in events)
    assert estimated_tokens([visible_message(item) for item in result["messages"]]) < 19000
    assert len(original[-1].content) > 100000 and original[-1].artifact is not None


async def test_repeated_overflow_is_three_requests_then_fitting_risk_index_and_restart_zero_calls():
    calls = []
    async def overflow(messages):
        calls.append(messages)
        assert "PRIVATE_REASONING" not in json.dumps([visible_message(item) for item in messages])
        raise DomainError("AGENT_CONTEXT_OVERFLOW", "明确超窗")
    async def emit(*args):
        pass
    journal = MemoryJournal()
    original = large_history(12)
    arguments = dict(window=ContextWindow(input_budget=12000, context_window=20000, output_tokens=512), summarize=overflow, emit=emit, journal=journal)
    result = await ContextCompactor(**arguments).compact(original)
    assert len(calls) == 3 and estimated_tokens([visible_message(item) for item in result]) <= 12000
    assert "OUTCOME_UNKNOWN" in json.dumps([visible_message(item) for item in result])
    await ContextCompactor(**arguments).compact(original)
    assert len(calls) == 3


async def test_completed_summary_reused_after_crash_before_main_response_and_metadata_does_not_change_key():
    calls = []
    async def summarize(messages):
        calls.append(messages)
        return "候选r34尚未发布，按工具回执核验"
    async def emit(*args):
        pass
    journal = MemoryJournal()
    original = large_history(4)
    args = dict(window=ContextWindow(input_budget=10000, context_window=20000, output_tokens=512), summarize=summarize, emit=emit, journal=journal)
    await ContextCompactor(**args).compact(original)
    original[1].response_metadata = {"private_changes": "not-model-visible"}
    await ContextCompactor(**args).compact(original)
    assert len(calls) == 1


async def test_all_user_text_and_latest_correction_keep_order_and_unfinished_args_unchanged():
    async def summarize(messages):
        return "较早工具事实"
    async def emit(*args):
        pass
    messages = large_history(4)
    correction = HumanMessage(content="后来的纠正：不要执行写入", id="steering")
    messages.append(correction)
    unfinished = AIMessage(content="", tool_calls=[{"name": "lookup", "id": "pending-call", "args": {"value": "original"}}])
    messages.append(unfinished)
    result = await ContextCompactor(window=ContextWindow(input_budget=10000, context_window=20000, output_tokens=512), summarize=summarize, emit=emit).compact(messages)
    assert result[-2].id == "steering" and result[-1].tool_calls == unfinished.tool_calls
    assert result[0].content == messages[0].content


async def test_oversized_user_goals_do_not_spend_summary_budget_or_drop_text():
    async def unexpected(messages):
        pytest.fail("不可压缩用户原文不得花费摘要请求")
    async def emit(*args):
        pass
    messages = [HumanMessage(content="早期目标" * 5000), AIMessage(content="历史" * 5000), HumanMessage(content="当前目标")]
    with pytest.raises(DomainError, match="完整用户目标"):
        await ContextCompactor(window=ContextWindow(input_budget=3000, context_window=None, output_tokens=512), summarize=unexpected, emit=emit).compact(messages)


def test_hidden_content_blocks_never_become_visible_strings_during_projection():
    from agent_platform.adapters.agent_runtime.context_projection import ContextEvidenceProjector
    message = AIMessage(content=[{"type": "thinking", "thinking": "PRIVATE_BLOCK" * 1000}, {"type": "text", "text": "公开回复" * 2000}])
    projected = ContextEvidenceProjector(scope="thread", text_limit=100).message(message, 0)
    assert "PRIVATE_BLOCK" not in json.dumps(visible_message(projected))
    assert "PRIVATE_BLOCK" not in json.dumps(visible_message(message))


async def test_second_compaction_preserves_original_unknown_receipt_reference():
    async def summarize(messages):
        return "摘要模型故意未保留任何风险引用"
    async def emit(*args):
        pass
    args = dict(window=ContextWindow(input_budget=20000, context_window=30000, output_tokens=512), summarize=summarize, emit=emit)
    first = await ContextCompactor(**args).compact(large_history(5))
    second_source = [*first, AIMessage(content="后续结果" * 20000), HumanMessage(content="继续原目标", id="second-user")]
    second = await ContextCompactor(**args).compact(second_source)
    text = json.dumps([visible_message(item) for item in second])
    assert "saved-0" in text and "OUTCOME_UNKNOWN" in text and "FAILED" in text


async def test_prompt_examples_do_not_accumulate_in_checkpoint_across_compactions():
    from agent_platform.modules.agents.schemas import PromptExample
    @tool
    async def large_result() -> str:
        """返回已完成的合成只读大结果。"""
        return "大结果" * 30000
    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "large_result", "id": "new", "args": {}}]), AIMessage(content="完成")])
    graph, client, budget, events = await setup_graph(model, window=20000, tools=[large_result],
        prompt_examples=[PromptExample(input="配置示例输入", output="配置示例答案")])
    try:
        result = await graph.ainvoke({"messages": large_history(6)}, {"configurable": {"thread_id": "examples"}}, durability="sync")
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "完成"
    assert not any(item.id and item.id.startswith("prompt-example:") for item in result["messages"])
    assert not any(item.additional_kwargs.get("managed_prompt_example") for item in result["messages"])


async def test_unknown_window_keeps_large_static_tools_and_shrinks_only_rejected_messages():
    @tool
    async def lookup(value: str) -> str:
        """合法固定工具。"""
        return value
    lookup.description = "合法固定工具契约说明" * 3000
    model = Model(responses=[AIMessage(content="窗口恢复成功")], overflow_once=True)
    graph, client, budget, events = await setup_graph(model, window=None, tools=[lookup])
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="原目标", id="original"), AIMessage(content="历史证据" * 20000), HumanMessage(content="当前目标", id="current")]},
            {"configurable": {"thread_id": "unknown-large-static"}})
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "窗口恢复成功"
    assert model.summary_count == 1 and len(budget.calls) == 3
    assert {"original", "current"}.issubset({item.id for item in result["messages"]})


async def test_known_window_keeps_large_fixed_schema_when_remaining_space_can_fit():
    @tool
    async def lookup(value: str) -> str:
        """固定工具。"""
        return value
    # 固定目录超过总窗口75%，仍为用户与摘要留出合法空间。
    lookup.description = "说明" * 5600
    model = Model(responses=[AIMessage(content="剩余窗口足够")])
    graph, client, budget, events = await setup_graph(model, window=17000, tools=[lookup])
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="原约束"), AIMessage(content="旧工具资料" * 30000), HumanMessage(content="当前任务")]},
            {"configurable": {"thread_id": "known-large-static"}})
    finally:
        await client.aclose()
    assert result["messages"][-1].content == "剩余窗口足够"
    assert model.summary_count == 1


async def test_compaction_headroom_does_not_discard_user_text_that_fits_hard_window():
    async def summarize(messages):
        return "原历史证据仍可核验"
    async def emit(*args):
        pass
    users = [HumanMessage(content="重要约束" * 150, id="earlier"), HumanMessage(content="当前目标", id="current")]
    source = [users[0], AIMessage(content="历史" * 20000), users[1]]
    result = await ContextCompactor(window=ContextWindow(input_budget=3000, context_window=None, output_tokens=512), summarize=summarize, emit=emit).compact(
        source, input_target=700, maximum_input=1800)
    assert [item.content for item in result if isinstance(item, HumanMessage) and not item.additional_kwargs.get("managed_summary")] == [item.content for item in users]


@pytest.mark.parametrize("failure_point", ["ledger", "event"])
async def test_summary_transport_retry_marker_never_wraps_failed_accounting(failure_point):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import httpx
    import openai

    from agent_platform.adapters.agent_runtime.budget import ModelReservation
    from agent_platform.adapters.agent_runtime.context_compaction import (
        SummaryRequestTemporaryFailure,
    )
    from agent_platform.adapters.agent_runtime.model_attempts import ModelAttemptController
    from agent_platform.modules.agents.schemas import RequestModelSelection

    failure = DomainError("AGENT_MODEL_UNAVAILABLE", "合成账本或事件持久失败")
    transport = openai.APIStatusError("synthetic", response=httpx.Response(429, request=httpx.Request("POST", "http://test")), body={})
    model = SimpleNamespace(_get_request_payload=lambda *args, **kwargs: {"messages": []}, _agenerate=AsyncMock(side_effect=transport))
    budget = SimpleNamespace(reserve_model=AsyncMock(return_value=ModelReservation(tokens=100, call_index=1)),
        finish_model=AsyncMock(side_effect=failure if failure_point == "ledger" else None))
    async def emit(kind, payload):
        if failure_point == "event" and kind == "model.attempt.failed":
            raise failure
    async def build():
        return model
    controller = ModelAttemptController(budget=budget, selection=RequestModelSelection(), deadline=None,
        build_model=build, emit=emit, purpose="context_summary")
    with pytest.raises(DomainError) as caught:
        await controller.generate([HumanMessage(content="摘要")], None, {})
    assert caught.value is failure and not isinstance(caught.value, SummaryRequestTemporaryFailure)
    assert model._agenerate.await_count == budget.reserve_model.await_count == 1


@pytest.mark.parametrize("code", ["AGENT_MODEL_UNAVAILABLE", "IDENTITY_REVOKED", "RUN_FENCED", "AGENT_TOKEN_BUDGET"])
async def test_untyped_control_failure_cannot_be_downgraded_to_summary_fallback(code):
    calls = []
    error = DomainError(code, "必须停止")
    async def summarize(messages):
        calls.append(messages)
        raise error
    async def emit(*args):
        pass
    with pytest.raises(DomainError) as caught:
        await ContextCompactor(window=ContextWindow(input_budget=12000, context_window=20000, output_tokens=512), summarize=summarize, emit=emit).compact(large_history(4))
    assert caught.value is error and len(calls) == 1


async def test_compaction_protocol_revision_invalidates_only_matching_summary_cache(monkeypatch):
    calls = []
    async def summarize(messages):
        calls.append(messages)
        return "完整的历史事实摘要"
    async def emit(*args):
        pass
    args = dict(window=ContextWindow(input_budget=12000, context_window=20000, output_tokens=512), summarize=summarize, emit=emit, journal=MemoryJournal())
    source = large_history(4)
    await ContextCompactor(**args).compact(source)
    monkeypatch.setattr(ContextLimits, "COMPACTION_PROTOCOL_VERSION", ContextLimits.COMPACTION_PROTOCOL_VERSION + 1)
    await ContextCompactor(**args).compact(source)
    assert len(calls) == 2


async def test_disabled_temporary_retries_use_index_without_reissuing_model_request():
    from agent_platform.adapters.agent_runtime.context_compaction import (
        SummaryRequestTemporaryFailure,
    )
    calls = []
    async def summarize(messages):
        calls.append(messages)
        raise SummaryRequestTemporaryFailure(0)
    async def emit(*args):
        pass
    result = await ContextCompactor(window=ContextWindow(input_budget=12000, context_window=20000, output_tokens=512), summarize=summarize, emit=emit, temporary_retry_limit=0).compact(large_history(4))
    assert len(calls) == 1 and result
