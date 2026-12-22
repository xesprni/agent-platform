"""验证输入契约升级的纯转换，保留原约束和策略格式，不改调用方对象。"""

import copy

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from agent_platform.modules.policies.business_id_maintenance import (
    with_business_id_input,
    with_sample_business_ids,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError


def bundle() -> JsonObject:
    """当前格式的最小可编译合成策略。"""
    return {
        "schema_version": 2,
        "graph": {"nodes": [{"id": "result", "kind": "output"}], "edges": []},
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"amount": {"$ref": "#/$defs/amount"}},
            "required": ["amount"],
            "$defs": {"amount": {"type": "integer", "minimum": 1}},
        },
    }


def test_input_upgrade_preserves_constraints_and_is_idempotent() -> None:
    original = bundle()
    before = copy.deepcopy(original)
    upgraded = with_business_id_input(original)
    assert original == before
    assert upgraded["schema_version"] == before["schema_version"]
    assert upgraded["graph"] == before["graph"]
    schema = upgraded["input_schema"]
    assert isinstance(schema, dict)
    assert schema["additionalProperties"] is False
    assert schema["$defs"] == {"amount": {"type": "integer", "minimum": 1}}
    assert schema["properties"] == {
        "amount": {"$ref": "#/$defs/amount"},
        "business_id": {"type": "string", "minLength": 1, "maxLength": 160},
    }
    assert schema["required"] == ["amount", "business_id"]
    assert with_business_id_input(upgraded) == upgraded


def test_existing_string_constraints_are_preserved_with_shared_upper_limit() -> None:
    original = bundle()
    original["input_schema"] = {
        "type": "object",
        "properties": {
            "business_id": {
                "type": "string",
                "minLength": 4,
                "maxLength": 80,
                "pattern": "^Order-",
                "description": "订单编号",
            },
        },
        "required": ["business_id"],
    }
    upgraded = with_business_id_input(original)
    assert upgraded["input_schema"] == original["input_schema"]


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array"},
        {"$ref": "#/$defs/request"},
        {"type": "object", "properties": {"business_id": {"type": "integer"}}},
        {"type": "object", "properties": {"business_id": {"type": "string", "minLength": 161}}},
        {"type": "object", "properties": {"business_id": {"type": "string", "maxLength": 0}}},
    ],
)
def test_ambiguous_or_impossible_input_schemas_are_explicit_conflicts(schema: JsonObject) -> None:
    original = bundle()
    original["input_schema"] = schema
    with pytest.raises(DomainError) as conflict:
        with_business_id_input(original)
    assert conflict.value.code == "BUSINESS_ID_SCHEMA_CONFLICT"


def test_legacy_policy_gets_only_input_declaration_without_format_upgrade() -> None:
    legacy: JsonObject = {"schema_version": 1, "graph": {"legacy": True}}
    upgraded = with_business_id_input(legacy)
    assert upgraded["schema_version"] == 1
    assert upgraded["graph"] == legacy["graph"]
    assert legacy == {"schema_version": 1, "graph": {"legacy": True}}
    assert upgraded["input_schema"] == {
        "type": "object",
        "properties": {
            "business_id": {"type": "string", "minLength": 1, "maxLength": 160},
        },
        "required": ["business_id"],
    }


@pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf"])
def test_composed_root_with_closed_branch_requires_explicit_upgrade(keyword: str) -> None:
    schema: JsonObject = {
        "type": "object",
        keyword: [{
            "type": "object",
            "properties": {"amount": {"type": "integer"}},
            "required": ["amount"],
            "additionalProperties": False,
        }],
    }
    assert Draft202012Validator(schema).is_valid({"amount": 1})
    naive_schema = copy.deepcopy(schema)
    naive_schema["properties"] = {"business_id": {"type": "string"}}
    naive_schema["required"] = ["business_id"]
    assert not Draft202012Validator(naive_schema).is_valid({"amount": 1, "business_id": "Order-1"})

    original = bundle()
    original["input_schema"] = schema
    before = copy.deepcopy(original)
    with pytest.raises(DomainError) as conflict:
        with_business_id_input(original)
    assert conflict.value.code == "BUSINESS_ID_SCHEMA_CONFLICT"
    assert original == before


def sample_requirements() -> JsonObject:
    """显式门禁与期望结果，编号维护不能据新运行结果反向重写。"""
    return {
        "fixed_samples_required": True,
        "historical_replay_required": True,
        "minimum_replay_samples": 3,
        "minimum_replay_coverage": 0.75,
        "fixed_samples": [
            {
                "id": "sample-a",
                "inputs": {"amount": 10, "nested": {"kept": True}},
                "expected_result": {"decision": "allow", "score": 1},
            },
        ],
    }


def test_sample_upgrade_changes_only_declared_input_business_id() -> None:
    original = sample_requirements()
    before = copy.deepcopy(original)
    upgraded = with_sample_business_ids(original, {"sample-a": "Order-0007"})
    expected = sample_requirements()
    samples = expected["fixed_samples"]
    assert isinstance(samples, list) and isinstance(samples[0], dict)
    inputs = samples[0]["inputs"]
    assert isinstance(inputs, dict)
    inputs["business_id"] = "Order-0007"
    assert original == before
    assert upgraded == expected
    assert with_sample_business_ids(upgraded, {"sample-a": "Order-0007"}) == upgraded


@pytest.mark.parametrize("identifiers", [{}, {"unknown": "Order-1"}])
def test_sample_upgrade_requires_exact_sample_name_set(identifiers: dict[str, str]) -> None:
    with pytest.raises(DomainError) as invalid_scope:
        with_sample_business_ids(sample_requirements(), identifiers)
    assert invalid_scope.value.code == "MAINTENANCE_SCOPE_INVALID"


@pytest.mark.parametrize("identifier", ["", " order", "x" * 161])
def test_sample_upgrade_validates_explicit_business_ids(identifier: str) -> None:
    with pytest.raises(ValidationError):
        with_sample_business_ids(sample_requirements(), {"sample-a": identifier})
