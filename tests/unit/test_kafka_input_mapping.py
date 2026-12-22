"""真实JSON Schema与Pointer映射验证，不通过重复实现计算预期值。"""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from agent_platform.modules.kafka_triggers.input_sources import KafkaInputSourceService
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.kafka_input_contracts import (
    KafkaInputDiagnostic,
    KafkaInputEntry,
    KafkaInputLimits,
    KafkaInputs,
)
from agent_platform.modules.policies.kafka_input_mapping import (
    KafkaInputError,
    KafkaInputMapper,
    MessageSchemaContract,
)
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


def message_schema():
    return {
        "type": "object",
        "properties": {
            "eventId": {"type": "string"},
            "userId": {"type": "string"},
            "time": {"type": "string", "format": "date-time"},
            "order": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "amount": {"type": "number"}},
                "required": ["id", "amount"],
            },
        },
        "required": ["eventId", "userId", "time", "order"],
    }


def example_message():
    return {
        "eventId": "E-001",
        "userId": "U-001",
        "time": "2026-11-02T10:00:00+08:00",
        "order": {"id": "O-001", "amount": 1000},
    }


def mapping_entry(schema=None):
    schema = schema or message_schema()
    return KafkaInputEntry(
        trigger_id="test-trigger",
        source_revision=1,
        source_schema=schema,
        source_schema_digest=digest(schema),
        request={
            "request_id": "/eventId",
            "business_id": "/order/id",
            "subject_id": "/userId",
            "event_time": "/time",
        },
        data={"amount": "/order/amount", "payload": ""},
    )


def test_mapping_preserves_values_and_raw_message_without_mutation():
    sample = example_message()
    before = deepcopy(sample)
    command = KafkaInputMapper.map(mapping_entry(), sample, "trusted")
    assert command.business_id == "O-001"
    assert command.scenario == "trusted"
    assert command.event_time.isoformat() == "2026-11-02T02:00:00+00:00"
    assert command.data["amount"] == 1000
    assert KafkaInputMapper.inputs(command)["data"]["payload"] == before
    assert sample == before


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.pop("eventId"),
        lambda value: value["order"].update(amount="1000"),
        lambda value: value.update(time="2026-11-02T10:00:00"),
        lambda value: value.update(userId=None),
    ],
)
def test_schema_rejection_never_leaks_values(mutate):
    sample = example_message()
    mutate(sample)
    with pytest.raises(KafkaInputError) as caught:
        KafkaInputMapper.map(mapping_entry(), sample, "trusted")
    assert caught.value.code == "KAFKA_SCHEMA_MISMATCH"
    assert "O-001" not in str(caught.value.diagnostics)
    assert caught.value.diagnostics[0].schema_path is not None


@pytest.mark.parametrize(
    "keyword,value",
    [
        ("$ref", "https://example.org/schema"),
        ("oneOf", []),
        ("pattern", "x+"),
        ("default", "x"),
        ("format", "email"),
    ],
)
def test_unsupported_schema_is_explicitly_rejected(keyword, value):
    schema = message_schema()
    schema["properties"]["eventId"][keyword] = value
    with pytest.raises(KafkaInputError) as caught:
        MessageSchemaContract.validate(schema)
    assert caught.value.code == "INVALID_KAFKA_SCHEMA"


def test_optional_selected_path_missing_is_not_defaulted():
    schema = message_schema()
    schema["properties"]["optional"] = {"type": ["string", "null"]}
    mapping = mapping_entry(schema).model_copy(update={"data": {"value": "/optional"}})
    with pytest.raises(KafkaInputError) as caught:
        KafkaInputMapper.map(mapping, example_message(), "trusted")
    assert caught.value.code == "KAFKA_MAPPING_PATH_MISSING"
    assert caught.value.diagnostics[0].source_pointer == "/optional"
    sample = example_message() | {"optional": None}
    assert KafkaInputMapper.map(mapping, sample, "trusted").data == {"value": None}


def test_pointer_special_keys_and_array_index_are_exact():
    schema = message_schema()
    schema["properties"]["a/b~c"] = {"type": "array", "items": {"type": "number"}}
    mapping = mapping_entry(schema).model_copy(update={"data": {"value": "/a~1b~0c/0"}})
    assert KafkaInputMapper.map(mapping, example_message() | {"a/b~c": [23]}, "trusted").data == {
        "value": 23
    }
    with pytest.raises(KafkaInputError):
        KafkaInputMapper.map(mapping, example_message() | {"a/b~c": []}, "trusted")


def test_reserved_business_field_and_duplicate_trigger_rejected():
    with pytest.raises(ValidationError):
        KafkaInputEntry.model_validate(
            mapping_entry().model_dump() | {"data": {"business_id": "/order/id"}}
        )
    with pytest.raises(ValidationError):
        KafkaInputs(schema_version=1, entries=[mapping_entry(), mapping_entry()])


def test_schema_digest_and_undeclared_paths_are_rejected():
    with pytest.raises(KafkaInputError):
        KafkaInputMapper.validate_mapping(
            mapping_entry().model_copy(update={"source_schema_digest": "0" * 64})
        )
    with pytest.raises(KafkaInputError):
        KafkaInputMapper.validate_mapping(
            mapping_entry().model_copy(update={"data": {"unknown": "/not-declared"}})
        )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "\ud800"])
def test_non_json_values_rejected_before_coercion(value):
    with pytest.raises(KafkaInputError) as caught:
        KafkaInputMapper.map(mapping_entry(), example_message() | {"extra": value}, "trusted")
    assert caught.value.code == "INVALID_KAFKA_PAYLOAD"


def test_field_catalog_includes_objects_and_required_paths():
    fields = {field.pointer: field for field in MessageSchemaContract.catalog(message_schema())}
    assert fields[""].label == "完整消息"
    assert fields["/order"].types == ["object"]
    assert fields["/order/amount"].required is True


def test_legacy_bundle_does_not_gain_null_mapping_or_change_snapshot_digest():
    raw = {
        "schema_version": 2,
        "graph": {"nodes": [{"id": "out", "kind": "output", "bindings": {}}]},
    }
    assert "kafka_inputs" not in PolicyBundle.model_validate(raw).model_dump(mode="json")
    assert PolicyCompiler().compile_snapshot(raw).bundle_digest == digest(raw)


def test_invalid_mapping_cannot_pass_policy_compiler():
    mapping = mapping_entry().model_dump()
    mapping["data"] = {"amount": "/unknown"}
    bundle = PolicyBundle.model_validate(
        {
            "schema_version": 2,
            "kafka_inputs": {"schema_version": 1, "entries": [mapping]},
            "graph": {"nodes": [{"id": "out", "kind": "output", "bindings": {}}]},
        }
    )
    with pytest.raises(KafkaInputError):
        PolicyCompiler().compile(bundle)


def test_normalized_schema_error_identifies_source_and_target_without_value():
    mapping = mapping_entry()
    command = KafkaInputMapper.map(mapping, example_message(), "trusted")
    with pytest.raises(KafkaInputError) as caught:
        KafkaInputMapper.validate_inputs(
            command,
            {
                "type": "object",
                "properties": {
                    "data": {
                        "type": "object",
                        "properties": {
                            "amount": {"type": "number", "maximum": 999},
                        },
                    }
                },
            },
            mapping,
        )
    diagnostic = caught.value.diagnostics[0]
    assert diagnostic.target_field == "data.amount"
    assert diagnostic.source_pointer == "/order/amount"
    assert diagnostic.schema_path == "/properties/data/properties/amount/maximum"
    assert "1000" not in str(caught.value.diagnostics)


def test_diagnostics_obey_utf8_byte_budget():
    error = KafkaInputError(
        "KAFKA_SCHEMA_MISMATCH",
        [
            KafkaInputDiagnostic(
                code="KAFKA_SCHEMA_MISMATCH",
                source_pointer="长" * 1024,
                schema_path="长" * 1024,
            )
            for _ in range(20)
        ],
    )
    assert 0 < len(error.diagnostics) < 20
    assert sum(len(item.model_dump_json().encode()) for item in error.diagnostics) <= (
        KafkaInputLimits.MAX_DIAGNOSTIC_BYTES
    )


def test_preview_schema_does_not_confuse_business_keys_with_keywords():
    schema = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "if": {"type": "object", "const": {"pattern": "literal"}},
        },
    }
    KafkaInputSourceService._bounded_preview_schema(schema)


@pytest.mark.parametrize("location", ["properties", "items", "prefixItems", "dependentSchemas"])
def test_preview_schema_rejects_nested_validation_keywords(location):
    child = {"type": "string", "pattern": "unsafe-regex"}
    nested = {"field": child} if location in {"properties", "dependentSchemas"} else (
        [child] if location == "prefixItems" else child
    )
    with pytest.raises(DomainError) as caught:
        KafkaInputSourceService._bounded_preview_schema({location: nested})
    assert caught.value.code == "INVALID_SCHEMA"
