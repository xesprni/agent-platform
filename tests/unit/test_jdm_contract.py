"""共享原生JDM说明经真实ZEN验证，格式拒绝和模型可见schema保持一致。"""

import json

import pytest
import zen
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_platform.modules.agents.tool_names import ComponentToolNames
from agent_platform.modules.agents.tools.components import UpsertRuleSetInput
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.changes.component_schemas import UpsertRuleSetCommand
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.shared.contracts import InputRejectedError


def policy(rule):
    return {"schema_version": 2, "graph": {"nodes": [
        {"id": "evaluate", "kind": "ruleset", "bindings": {"value": "request.value"}, "config": {"rule_ref": "format.jdm"}},
        {"id": "result", "kind": "output", "bindings": {"copy": "nodes.evaluate.copy"}},
    ], "edges": []}, "rules": {"format.jdm": rule}}


def test_shared_schema_example_is_real_compilable_jdm_without_business_thresholds():
    example = json.loads(JdmContract.EXAMPLE_JSON)
    plan = PolicyCompiler().compile_snapshot(policy(example))
    decision = zen.ZenEngine().create_decision(JdmContract.EXAMPLE_JSON)
    decision.validate()
    assert decision.evaluate({"value": 23})["result"] == {"copy": 23}
    assert decision.evaluate({"value": 47})["result"] == {"copy": 47}
    assert set(plan.bundle.rules) == {"format.jdm"}
    for schema in [UpsertRuleSetInput, UpsertRuleSetCommand]:
        description = schema.model_json_schema()["properties"]["content"]["description"]
        assert description == JdmContract.CONTENT_DESCRIPTION
        assert JdmContract.EXAMPLE_JSON in description
        for node_type in JdmContract.NODE_TYPES:
            assert node_type in description
    factory = object.__new__(AgentToolFactory)
    actual_tool = factory._tool("rules_rulesets_upsert", ComponentToolNames.RULESETS_UPSERT, UpsertRuleSetInput.model_json_schema())
    visible = convert_to_openai_tool(actual_tool)["function"]["parameters"]["properties"]["content"]
    assert visible["description"] == JdmContract.CONTENT_DESCRIPTION


@pytest.mark.parametrize("node", [
    {"kind": "rule"}, {"type": "rule"}, {"type": "functionNode"},
    {"type": ["expressionNode"]}, {"type": {"name": "expressionNode"}}, "expressionNode",
])
def test_wrong_native_node_shape_has_safe_type_and_field_guidance(node):
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(policy({"nodes": [node], "edges": []}))
    error = caught.value
    assert error.code == "UNSAFE_RULE_NODE"
    assert 'rules["format.jdm"].nodes[0].type' in error.message
    assert JdmContract.NODE_TYPE_GUIDANCE in error.message
    assert error.correction == JdmContract.STRUCTURE_GUIDANCE
    assert "functionNode" not in JdmContract.ALLOWED_NODE_TYPES


def test_flat_rule_array_receives_native_nodes_and_edges_guidance():
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(policy({"rules": [{"condition": "private-secret-value"}]}))
    assert caught.value.code == "INVALID_RULE"
    assert JdmContract.STRUCTURE_GUIDANCE in caught.value.message
    assert "sourceId" in caught.value.message and "targetId" in caught.value.message
    assert "private-secret-value" not in caught.value.message
