"""候选局部维护的纯结构约束，事务与CAS另由真实MySQL测试证明。"""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from agent_platform.modules.changes.component_document import CandidateDocument
from agent_platform.modules.changes.component_references import component_references
from agent_platform.modules.changes.component_schemas import PatchCandidateCommand
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import JsonObject, PolicyEdge, PolicyNode
from agent_platform.shared.contracts import DomainError


def graph_bundle() -> JsonObject:
    """包含节点绑定、显式边和未完成规则引用的固定样本。"""
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "source", "kind": "aggregate", "config": {"expressions": {"value": "1"}}},
                {"id": "out", "kind": "output", "bindings": {"value": "nodes.source.value"}},
            ],
            "edges": [{"source": "source", "target": "out"}],
        },
        "input_schema": {"type": "object", "description": "保留人工说明"},
    }


def test_node_removal_requires_explicit_edge_and_consumer_edits():
    original = graph_bundle()
    frozen = deepcopy(original)
    document = CandidateDocument(original)
    document.remove_node("source")
    with pytest.raises(DomainError) as blocked:
        document.require_no_new_dangling()
    assert blocked.value.code == "CANDIDATE_REFERENCE_INVALID"
    assert "bindings.value" in blocked.value.message and "edges" in blocked.value.message
    document.remove_edge(PolicyEdge(source="source", target="out"))
    document.upsert_node(PolicyNode(id="out", kind="output"))
    document.require_no_new_dangling()
    assert original == frozen
    assert document.bundle["input_schema"] == original["input_schema"]


def test_untouched_incomplete_reference_survives_array_position_change():
    raw = graph_bundle()
    raw["graph"] = {
        "nodes": [
            {"id": "remove", "kind": "output"},
            {"id": "unfinished", "kind": "ruleset", "config": {"rule_ref": "not_yet_created"}},
        ]
    }
    document = CandidateDocument(raw)
    document.remove_node("remove")
    document.require_no_new_dangling()
    assert any(
        item.reference == "not_yet_created" for item in component_references(document.bundle)
    )


def test_nested_rule_and_result_target_references_are_reported():
    raw: JsonObject = {
        "schema_version": 2,
        "rules": {
            "parent": {
                "nodes": [{"id": "child-ref", "type": "decisionNode", "content": {"key": "child"}}]
            }
        },
        "outputs": [{"connection_ref": "sink"}],
        "operations": {"lookup": {"connection_ref": "source"}},
    }
    references = component_references(raw)
    assert {(item.kind, item.reference) for item in references} == {
        ("ruleset", "child"),
        ("connection", "sink"),
        ("connection", "source"),
    }
    assert "child-ref" in references[-1].path


def test_patch_schema_is_bounded_discriminated_and_has_no_arbitrary_json_pointer():
    PatchCandidateCommand(
        change_id="c",
        expected_revision=1,
        actions=[{"action": "set_input_schema", "value": {"type": "object"}}],
    )
    for actions in (
        [],
        [{"action": "replace", "path": "/schema_version", "value": 1}],
        [{"action": "set_input_schema", "value": {}}] * 51,
    ):
        with pytest.raises(ValidationError):
            PatchCandidateCommand.model_validate(
                {"change_id": "c", "expected_revision": 1, "actions": actions}
            )


def test_complete_compilation_keeps_data_operation_rejections_after_validator_extraction():
    raw = graph_bundle()
    raw["connections"] = {
        "source": {
            "id": "conn",
            "revision": 1,
            "kind": "http",
            "config": {"base_url": "https://source.invalid"},
        }
    }
    raw["operations"] = {"lookup": {"connection_ref": "source", "path": "//different.invalid"}}
    with pytest.raises(DomainError) as rejected:
        PolicyCompiler().compile_snapshot(raw)
    assert rejected.value.code == "INVALID_HTTP_PATH"


def test_fallback_actions_are_strict_and_share_tool_schema():
    """工具复用同一具名动作，拒绝以 null 或额外字段伪造清除。"""
    from agent_platform.modules.agents.tools.components import PatchDraftInput

    actions = [
        {"action": "set_fallback", "value": {"result": {}}},
        {"action": "clear_fallback"},
    ]
    command = PatchCandidateCommand.model_validate(
        {"change_id": "candidate", "expected_revision": 1, "actions": actions}
    )
    tool = PatchDraftInput.model_validate(command.model_dump())
    assert tool.actions == command.actions
    for action in (
        {"action": "set_fallback", "value": None},
        {"action": "set_fallback", "value": {"result": []}},
        {"action": "clear_fallback", "value": {}},
    ):
        with pytest.raises(ValidationError):
            PatchDraftInput.model_validate({"actions": [action]})
