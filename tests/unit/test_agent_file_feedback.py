"""真实 SDK 文件工具拒绝：模型继续、统一计数/事件和状态不被重复修改。"""

import pytest
from deepagents.backends.utils import create_file_data
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_agent_context_compaction import Model, setup_graph


@pytest.mark.parametrize(("name", "arguments"), [
    ("ls", {"path": "/workspace/../"}),
    ("read_file", {"file_path": "/workspace/missing.md"}),
    ("write_file", {"file_path": "/workspace/\x00", "content": "不得写入"}),
    ("edit_file", {"file_path": "/workspace/keep.md", "old_string": "不存在", "new_string": "不得修改"}),
    ("glob", {"pattern": "*.md", "path": "/workspace/\x00"}),
    ("grep", {"pattern": "查找", "path": "/workspace/../"}),
])
async def test_each_sdk_file_tool_rejection_is_visible_and_does_not_change_files(name, arguments):
    """六工具经过生产装配；覆盖来源输入拒绝及 SDK 原生错误消息。"""
    model = Model(responses=[
        AIMessage(content="", tool_calls=[{"name": name, "args": arguments, "id": "rejected"}]),
        AIMessage(content="已收到拒绝，保留原文件并说明限制"),
    ])
    graph, client, budget, events = await setup_graph(model, allow_files=True)
    original = create_file_data("保留内容")
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="验证文件工具")],
            "files": {"/workspace/keep.md": original}}, {"configurable": {"thread_id": name}})
    finally:
        await client.aclose()
    errors = [message for message in result["messages"] if isinstance(message, ToolMessage) and message.status == "error"]
    assert len(errors) == 1 and errors[0].tool_call_id == "rejected"
    assert result["messages"][-1].content == "已收到拒绝，保留原文件并说明限制"
    assert result["files"]["/workspace/keep.md"] == original
    assert budget.tools == 1
    started = [payload for kind, payload in events if kind == "tool.started"]
    completed = [payload for kind, payload in events if kind == "tool.completed"]
    assert len(started) == len(completed) == 1
    assert completed[0]["status"] == "error" and completed[0]["tool_call_id"] == "rejected"


async def test_sdk_parallel_file_rejection_is_counted_before_corrected_call():
    """SDK 早返回的同路径拒绝也经 guard；首个成功写入只发生一次。"""
    path = "/workspace/parallel.md"
    model = Model(responses=[
        AIMessage(content="", tool_calls=[
            {"name": "write_file", "args": {"file_path": path, "content": "首个内容"}, "id": "first"},
            {"name": "write_file", "args": {"file_path": path, "content": "不得覆盖"}, "id": "parallel"},
        ]),
        AIMessage(content="", tool_calls=[{"name": "edit_file", "args": {
            "file_path": path, "old_string": "首个内容", "new_string": "修正完成"}, "id": "corrected"}]),
        AIMessage(content="原成功调用未重放，已修正剩余操作"),
    ])
    graph, client, budget, events = await setup_graph(model, allow_files=True)
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="验证并行文件输入")],
            "files": {}}, {"configurable": {"thread_id": "parallel"}})
    finally:
        await client.aclose()
    messages = {message.tool_call_id: message for message in result["messages"] if isinstance(message, ToolMessage)}
    assert set(messages) == {"first", "parallel", "corrected"}
    assert messages["parallel"].status == "error" and "parallel" in str(messages["parallel"].content)
    assert messages["first"].status == messages["corrected"].status == "success"
    assert result["files"][path]["content"] == "修正完成"
    assert budget.tools == 3
    completed = {payload["tool_call_id"]: payload for kind, payload in events if kind == "tool.completed"}
    assert set(completed) == set(messages) and completed["parallel"]["status"] == "error"
    assert len([kind for kind, _ in events if kind == "tool.started"]) == 3
