"""使用锁定真实ZEN验证静态诊断定位与敏感正文隔离。"""

import pytest

from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.shared.contracts import InputRejectedError


def document():
    return {"schema_version": 2, "graph": {"nodes": [
        {"id": "agg", "kind": "aggregate", "config": {"expressions": {"retained": "1 + 2"}}},
        {"id": "result", "kind": "output"},
    ], "edges": []}}


@pytest.mark.parametrize("field", ["expressions", "when"])
def test_real_zen_error_identifies_exact_node_and_field_without_expression(field):
    value = document()
    config = value["graph"]["nodes"][0]["config"]
    invalid = "private_source_value + ("
    if field == "expressions":
        config[field]["priority_score"] = invalid
        path = 'graph.nodes["agg"].config.expressions["priority_score"]'
    else:
        config[field] = invalid
        path = 'graph.nodes["agg"].config.when'
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(value)
    assert caught.value.code == "INVALID_EXPRESSION"
    assert path in caught.value.message
    assert "private_source_value" not in caught.value.message
    assert "private_source_value" not in caught.value.correction
    assert config["expressions"]["retained"] == "1 + 2"


@pytest.mark.parametrize(("rule", "suffix", "code"), [
    ({}, ".nodes", "INVALID_RULE"),
    ({"nodes": [{"type": "functionNode"}]}, ".nodes[0]", "UNSAFE_RULE_NODE"),
    ({"nodes": [{"type": "decisionNode", "content": {"key": "missing"}}]}, ".nodes[0].content.key", "UNKNOWN_RULE"),
    ({"nodes": [{"type": "inputNode"}]}, "", "INVALID_RULE"),
])
def test_ruleset_rejections_identify_requested_rule_with_real_zen_loader(rule, suffix, code):
    value = document()
    value["rules"] = {"approval.jdm": rule}
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(value)
    assert caught.value.code == code
    assert f'rules["approval.jdm"]{suffix}' in caught.value.message


def test_expression_location_is_bounded_and_escapes_control_characters():
    value = document()
    key = 'field\n"' + "x" * 10000
    value["graph"]["nodes"][0]["config"]["expressions"][key] = "private + ("
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(value)
    assert caught.value.code == "INVALID_EXPRESSION"
    assert len(caught.value.message) < 300
    assert "\n" not in caught.value.message and "private" not in caught.value.message
    assert "…" in caught.value.message


@pytest.mark.parametrize(("mutation", "code", "hints"), [
    (lambda b: b["graph"]["nodes"][1]["config"]["input_schema"]["properties"]["count"].update({"x-feature-unit": "CNY"}),
     "FEATURE_UNIT_MISMATCH", ["x-feature-unit", '"count"', '"CNY"']),
    (lambda b: b["graph"]["nodes"][1]["config"]["input_schema"]["properties"]["count"].update(type="string"),
     "FEATURE_TYPE_MISMATCH", ['"integer"', '"string"']),
    (lambda b: b["operations"]["lookup"]["features"]["count"].update(missing="allow_null"),
     "FEATURE_NULLABILITY_MISMATCH", ["null", '"integer"']),
])
def test_feature_consumer_diagnostic_locates_binding_and_required_schema(mutation, code, hints):
    from test_feature_contracts import feature_bundle

    value = feature_bundle()
    mutation(value)
    with pytest.raises(InputRejectedError) as caught:
        PolicyCompiler().compile_snapshot(value)
    assert caught.value.code == code
    assert 'graph.nodes["feature"].bindings["count"]' in caught.value.message
    assert 'graph.nodes["feature"].config.input_schema.properties["count"]' in caught.value.message
    for hint in hints:
        assert hint in caught.value.message
