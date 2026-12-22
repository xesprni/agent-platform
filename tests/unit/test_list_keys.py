"""名单联合键的业务边界：严格类型、全部字段相等、时区与兼容扩展。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.lists.contracts import (
    ListDefinition,
    ListFieldDefinition,
    ListFieldType,
    ListKind,
)
from agent_platform.modules.lists.keys import ListKeyCodec, definition_digest
from agent_platform.shared.contracts import DomainError


def field(
    name: str, kind: ListFieldType = ListFieldType.STRING, *, required: bool = True
) -> ListFieldDefinition:
    return ListFieldDefinition(name=name, label=name, type=kind, required=required)


def test_joint_keys_preserve_values_and_reject_partial_or_extra_match():
    definition = ListDefinition(
        fields=[
            field("merchant"),
            field("device"),
            field("score", ListFieldType.NUMBER, required=False),
        ],
        match_fields=["merchant", "device"],
    )
    first = ListKeyCodec.digest(definition, {"merchant": "M1", "device": "A"})
    assert first == ListKeyCodec.digest(definition, {"device": "A", "merchant": "M1"})
    assert first != ListKeyCodec.digest(definition, {"merchant": "M2", "device": "A"})
    assert first != ListKeyCodec.digest(definition, {"merchant": "M1", "device": "a"})
    assert first != ListKeyCodec.digest(definition, {"merchant": "M1 ", "device": "A"})
    for values, expected in [
        ({"merchant": "M1"}, "LIST_KEY_INCOMPLETE"),
        ({"merchant": "M1", "device": "A", "score": 3}, "LIST_FIELD_INVALID"),
    ]:
        with pytest.raises(DomainError) as error:
            ListKeyCodec.validate(definition, values, match_only=True)
        assert error.value.code == expected


@pytest.mark.parametrize(
    "kind,value",
    [
        (ListFieldType.INTEGER, True),
        (ListFieldType.INTEGER, 1.0),
        (ListFieldType.INTEGER, 9007199254740992),
        (ListFieldType.NUMBER, False),
        (ListFieldType.NUMBER, 10**400),
        (ListFieldType.NUMBER, float("nan")),
        (ListFieldType.STRING, 1),
        (ListFieldType.DATETIME, "2026-10-27T12:00:00"),
    ],
)
def test_invalid_scalars_are_not_coerced(kind, value):
    definition = ListDefinition(fields=[field("key", kind)], match_fields=["key"])
    with pytest.raises(DomainError, match="values.key"):
        ListKeyCodec.validate(definition, {"key": value})


def test_zero_false_numbers_and_timestamps_have_explicit_semantics():
    definition = ListDefinition(
        fields=[
            field("enabled", ListFieldType.BOOLEAN),
            field("amount", ListFieldType.NUMBER),
            field("at", ListFieldType.DATETIME),
        ],
        match_fields=["enabled", "amount", "at"],
    )
    first = ListKeyCodec.digest(
        definition, {"enabled": False, "amount": 0, "at": "2026-10-27T12:00:00+08:00"}
    )
    assert first == ListKeyCodec.digest(
        definition, {"enabled": False, "amount": 0.0, "at": "2026-10-27T04:00:00Z"}
    )
    assert first != ListKeyCodec.digest(
        definition, {"enabled": True, "amount": 0, "at": "2026-10-27T04:00:00Z"}
    )


def test_optional_field_or_display_label_does_not_change_member_index():
    first = ListDefinition(fields=[field("id")], match_fields=["id"])
    added = ListDefinition(fields=[field("id"), field("note", required=False)], match_fields=["id"])
    assert ListKeyCodec.digest(first, {"id": "1"}) == ListKeyCodec.digest(
        added, {"id": "1", "note": "说明"}
    )
    renamed = ListDefinition(
        fields=[first.fields[0].model_copy(update={"label": "用户编号"})], match_fields=["id"]
    )
    assert definition_digest(ListKind.BLACK, first) == definition_digest(ListKind.BLACK, renamed)
    assert definition_digest(ListKind.BLACK, first) != definition_digest(ListKind.WHITE, first)


def test_invalid_field_contract_and_member_size_rejected():
    with pytest.raises(ValidationError):
        ListDefinition(fields=[field("id", required=False)], match_fields=["id"])
    with pytest.raises(ValidationError):
        ListDefinition(fields=[field("id"), field("id")], match_fields=["id"])
    definition = ListDefinition(fields=[field("id")], match_fields=["id"])
    with pytest.raises(DomainError):
        ListKeyCodec.validate(definition, {"id": "x" * 4097})
