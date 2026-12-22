"""消息条件解释不执行代码；预览与真实接收共用类型和缺失字段语义。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.kafka_triggers.message_routing import (
    MessageRouteMatcher,
    MessageRoutingRule,
)
from agent_platform.modules.kafka_triggers.schemas import UpdateKafkaTriggerCommand


def rule(operator="EQ", value="withdrawal", pointer="/data/type", mode="ALL"):
    return MessageRoutingRule.model_validate(
        {"mode": mode, "conditions": [{"pointer": pointer, "operator": operator, "value": value}]}
    )


@pytest.mark.parametrize(
    ("operator", "expected", "actual", "matched"),
    [
        ("EQ", 3, 3, True),
        ("EQ", 1, True, False),
        ("EQ", "3", 3, False),
        ("NE", None, False, True),
        ("IN", [1, 2], True, False),
        ("IN", ["3", 3], 3, True),
        ("GT", 5, 6, True),
        ("GT", 5, "6", False),
        ("GT", 5, True, False),
        ("GTE", 5, 5, True),
        ("LT", 5, 4, True),
        ("LTE", 5, 5, True),
        ("CONTAINS", "with", "withdrawal", True),
        ("CONTAINS", 3, [2, 3], True),
        ("CONTAINS", 1, [True], False),
        ("EXISTS", True, None, True),
    ],
)
def test_typed_conditions(operator, expected, actual, matched):
    assert (
        MessageRouteMatcher.matches({"data": {"type": actual}}, rule(operator, expected)) is matched
    )


@pytest.mark.parametrize(
    "operator,value,expected",
    [("NE", 1, False), ("EQ", None, False), ("EXISTS", True, False), ("EXISTS", False, True)],
)
def test_missing_fields_are_not_implicit_negative_matches(operator, value, expected):
    assert MessageRouteMatcher.matches({}, rule(operator, value)) is expected


def test_pointer_escaping_array_and_all_any():
    grouped = MessageRoutingRule.model_validate(
        {
            "mode": "ANY",
            "conditions": [
                {"pointer": "/missing", "operator": "EQ", "value": 1},
                {"pointer": "/a~1b/0/~0", "operator": "EQ", "value": 2},
            ],
        }
    )
    assert MessageRouteMatcher.matches({"a/b": [{"~": 2}]}, grouped)
    assert not MessageRouteMatcher.matches(
        {"a/b": [{"~": 2}]}, grouped.model_copy(update={"mode": "ALL"})
    )
    assert MessageRouteMatcher.matches({}, None)


@pytest.mark.parametrize(
    "payload", [b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e309}', b"bad", b"\xff"]
)
def test_invalid_raw_json_is_rejected(payload):
    with pytest.raises((ValueError, UnicodeError)):
        MessageRouteMatcher.parse(payload)


@pytest.mark.parametrize(
    "definition",
    [
        {"mode": "ALL", "conditions": []},
        {"mode": "ALL", "conditions": [{"pointer": "data.type", "operator": "EQ", "value": 1}]},
        {"mode": "ALL", "conditions": [{"pointer": "/bad~2", "operator": "EQ", "value": 1}]},
        {"mode": "ALL", "conditions": [{"pointer": "/x", "operator": "GT", "value": "5"}]},
        {"mode": "ALL", "conditions": [{"pointer": "/x", "operator": "IN", "value": []}]},
        {
            "mode": "ALL",
            "conditions": [{"pointer": "/x", "operator": "EQ", "value": {"code": "x"}}],
        },
    ],
)
def test_invalid_or_unbounded_rules_do_not_enter_snapshots(definition):
    with pytest.raises(ValidationError):
        MessageRoutingRule.model_validate(definition)


def test_conditions_can_be_cleared_explicitly():
    command = UpdateKafkaTriggerCommand(expected_revision=1, routing_rule=None)
    assert command.model_dump(exclude_unset=True) == {"expected_revision": 1, "routing_rule": None}
