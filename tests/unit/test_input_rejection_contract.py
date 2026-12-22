"""输入拒绝的类型和诊断边界；相同错误码不推断执行安全。"""

import pytest
from pydantic import ValidationError

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.tools.components import UpsertOperationInput
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation


@pytest.mark.parametrize("code", ["CONNECTION_NOT_FOUND", "FEATURE_DECLARATION_MISSING", "LIST_FIELD_INVALID",
                                  "DATABASE_ACCESS_DENIED", "REVISION_CONFLICT", "AUDIT_WRITE_FAILED", "DATABASE_OUTCOME_UNKNOWN"])
def test_code_alone_never_proves_a_safe_input_rejection(code):
    assert RecoverableToolErrors.message(DomainError(code, "安全正文"), name="tool", tool_call_id="id") is None


def test_schema_feedback_contains_location_without_input_or_custom_exception_body():
    with pytest.raises(ValidationError) as caught:
        UpsertOperationInput.model_validate({"operation_ref": "test", "operation": {"connection_ref": "dev", "max_rows": "private-value"}})
    error = InputValidation.rejected(caught.value)
    assert "operation.max_rows" in error.message and "int_parsing" in error.message
    assert "private-value" not in error.message
    result = RecoverableToolErrors.message(error, name="data_operations_upsert", tool_call_id="exact-call")
    assert result.tool_call_id == "exact-call" and result.status == "error"


def test_candidate_structural_schema_rejection_is_safe_but_snapshot_digest_failure_is_fatal():
    compiler = PolicyCompiler()
    candidate = {"schema_version": 2, "graph": {"nodes": [{"id": "broken", "kind": "invented"}], "edges": []}}
    with pytest.raises(InputRejectedError) as schema:
        compiler.compile_snapshot(candidate)
    assert "graph.nodes.0.kind" in schema.value.message
    with pytest.raises(DomainError) as digest:
        compiler.compile_snapshot(candidate, "incorrect-digest")
    assert type(digest.value) is DomainError and digest.value.code == "BUNDLE_DIGEST_MISMATCH"


def test_input_size_rejection_does_not_reclassify_output_snapshot_failures():
    from agent_platform.shared.json import check_size
    oversized = {"field": "合成输入" * 20}
    with pytest.raises(InputRejectedError) as input_error:
        InputValidation.check_size(oversized, 10)
    assert RecoverableToolErrors.message(input_error.value, name="rules_save_draft", tool_call_id="oversized").status == "error"
    with pytest.raises(DomainError) as output_error:
        check_size(oversized, 10)
    assert type(output_error.value) is DomainError
    assert RecoverableToolErrors.message(output_error.value, name="rules_save_draft", tool_call_id="output") is None


async def test_sdk_file_input_limit_returns_tool_feedback_and_preserves_next_turn(monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from test_agent_context_compaction import Model, setup_graph

    from agent_platform.adapters.agent_runtime.factory import RuntimeLimits

    monkeypatch.setattr(RuntimeLimits, "MAX_TOOL_BYTES", 128)
    model = Model(responses=[
        AIMessage(content="", tool_calls=[{"name": "read_file", "id": "too-big", "args": {"file_path": "/" + "a" * 200}}]),
        AIMessage(content="已收到文件输入过大反馈"),
    ])
    graph, client, budget, events = await setup_graph(model, allow_files=True)
    try:
        result = await graph.ainvoke({"messages": [HumanMessage(content="读取文件")]}, {"configurable": {"thread_id": "file-limit"}})
    finally:
        await client.aclose()
    errors = [item for item in result["messages"] if isinstance(item, ToolMessage) and item.status == "error"]
    assert errors[0].tool_call_id == "too-big" and "PAYLOAD_TOO_LARGE" in str(errors[0].content)
    assert budget.tools == 1 and result["messages"][-1].content == "已收到文件输入过大反馈"
