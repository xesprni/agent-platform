"""实际 SDK 调用保留知识内容，诊断输入、输出和流式失败路径不落查询及文档。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from test_agent_context_compaction import Budget, Model, setup_graph

from agent_platform.adapters.agent_runtime.event_payloads import (
    EventOutputBuffer,
    EventPayloadSnapshot,
)
from agent_platform.adapters.agent_runtime.model_attempts import ModelAttemptController
from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.schemas import RequestModelSelection
from agent_platform.shared.contracts import DomainError

QUERY = "仅供模型检索的词"
BODY = "不可落盘的文档命中片段"


@pytest.mark.parametrize("code", ["KNOWLEDGE_PATH", "OPENVIKING_MISSING", "OPENVIKING_INVALID"])
async def test_guarded_execution_recovers_without_leaking_arguments(code):
    received = []

    @tool
    async def knowledge_search(query: str) -> str:
        """在授权范围内检索。"""
        received.append(query)
        if len(received) == 1:
            raise DomainError(code, QUERY, 404)
        return BODY

    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "knowledge_search",
                    "args": {"query": QUERY + identifier},
                    "id": identifier,
                }
            ],
        )
        for identifier in ("a", "b")
    ]
    graph, client, budget, events = await setup_graph(
        Model(responses=[*responses, AIMessage(content=BODY)]), tools=[knowledge_search]
    )
    try:
        answer = await graph.ainvoke(
            {"messages": [HumanMessage(content=QUERY)]},
            {"configurable": {"thread_id": "knowledge"}},
        )
    finally:
        await client.aclose()
    assert received == [QUERY + "a", QUERY + "b"] and budget.tools == 2
    results = [m for m in answer["messages"] if isinstance(m, ToolMessage)]
    assert results[0].status == "error" and json.loads(results[0].content)["error"]["recoverable"]
    assert QUERY not in results[0].content and results[1].content == BODY
    assert answer["messages"][-1].content == BODY
    assert [name for name, _ in events].count("model.attempt.completed") == 3
    assert [name for name, _ in events].count("tool.completed") == 2
    assert QUERY not in repr(events) and BODY not in repr(events)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("OPENVIKING_INVALID", 502),
        ("KNOWLEDGE_SCOPE", 403),
        ("OPENVIKING_IDENTITY", 403),
        ("LEASE_LOST", 409),
        ("OPENVIKING_UNAVAILABLE", 503),
    ],
)
def test_tool_fence_and_server_failures_stop(code, status):
    assert (
        RecoverableToolErrors.message(
            DomainError(code, "失败", status), name="knowledge_read", tool_call_id="a"
        )
        is None
    )
    assert (
        RecoverableToolErrors.message(
            DomainError("OPENVIKING_MISSING", "失败", 404), name="other", tool_call_id="a"
        )
        is None
    )


def test_sdk_and_wire_snapshots_omit_linked_results_and_split_arguments():
    messages = [
        AIMessage(
            content="", tool_calls=[{"name": "knowledge_read", "args": {"path": QUERY}, "id": "r"}]
        ),
        ToolMessage(content=BODY, tool_call_id="r"),
    ]
    payload = {
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {"function": {"name": "knowledge_search", "arguments": QUERY}, "id": "r"}
                ],
            },
            {"role": "tool", "tool_call_id": "r", "content": BODY},
        ]
    }
    output = EventOutputBuffer()
    for name, args in [("knowledge_", '{"q":"'), ("browse", QUERY + '"}')]:
        output.append(
            AIMessageChunk(
                content="", tool_call_chunks=[{"index": 0, "name": name, "args": args, "id": None}]
            )
        )
    for result in [
        EventPayloadSnapshot.capture(messages),
        EventPayloadSnapshot.capture(payload),
        EventPayloadSnapshot.capture(
            ToolMessage(name="knowledge_read", tool_call_id="r", content=BODY)
        ),
        output.snapshot(),
    ]:
        assert result["redacted"] and QUERY not in repr(result) and BODY not in repr(result)
    assert messages[1].content == BODY


@pytest.mark.parametrize("mode", ["generate", "stream", "failed"])
async def test_model_attempt_redacts_private_turns_only_in_diagnostics(mode):
    events = []

    async def emit(kind, payload):
        events.append((kind, payload))

    messages = [HumanMessage(content=QUERY), ToolMessage(content=BODY, tool_call_id="r")]

    async def chunks(sent, **kwargs):
        assert sent is messages
        yield ChatGenerationChunk(message=AIMessageChunk(content=BODY))
        if mode == "failed":
            raise ValueError("模型异常")

    model = SimpleNamespace(
        _get_request_payload=lambda sent, **kw: {"messages": [item.content for item in sent]},
        _agenerate=AsyncMock(
            return_value=ChatResult(generations=[ChatGeneration(message=AIMessage(content=BODY))])
        ),
        _astream=chunks,
    )
    controller = ModelAttemptController(
        budget=Budget(),
        selection=RequestModelSelection(),
        deadline=None,
        build_model=AsyncMock(return_value=model),
        emit=emit,
        protect_knowledge=True,
    )
    if mode == "generate":
        assert (await controller.generate(messages, None, {})).generations[
            0
        ].message.content == BODY
        assert model._agenerate.call_args.args[0] is messages
    elif mode == "stream":
        assert [
            item.message.content async for item in controller.stream(messages, None, None, {})
        ] == [BODY]
    else:
        with pytest.raises(DomainError):
            async for _ in controller.stream(messages, None, None, {}):
                pass
    assert events[0][1]["input"]["redacted"] and events[-1][1]["output"]["redacted"]
    assert BODY not in repr(events) and QUERY not in repr(events)
