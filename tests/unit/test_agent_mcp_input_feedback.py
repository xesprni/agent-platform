"""MCP 本地输入拒绝与固定目录 Schema 损坏必须区分。"""

import pytest

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.shared.contracts import DomainError, InputRejectedError


def test_mcp_instance_validation_is_explicit_input_feedback():
    schema = {"type": "object", "properties": {"value": {"type": "integer"}}, "required": ["value"]}
    with pytest.raises(InputRejectedError) as rejected:
        AgentToolFactory._validate_mcp_arguments(schema, {"value": "private-model-value"})
    message = RecoverableToolErrors.message(rejected.value, name="mcp_test", tool_call_id="same-call")
    assert message.status == "error" and message.tool_call_id == "same-call"
    assert "private-model-value" not in str(message.content)


def test_mcp_unresolvable_frozen_schema_is_not_model_input_feedback():
    with pytest.raises(DomainError) as rejected:
        AgentToolFactory._validate_mcp_arguments({"type": "object", "$ref": "#/$defs/missing"}, {})
    assert type(rejected.value) is DomainError and rejected.value.code == "INVALID_AGENT_SCHEMA"
    assert RecoverableToolErrors.message(rejected.value, name="mcp_test", tool_call_id="same-call") is None
