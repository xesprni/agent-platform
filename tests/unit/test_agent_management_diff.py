"""配置结构差异保留数组顺序、空值语义和有界返回。"""

from agent_platform.modules.agents.config_diff import AgentConfigDiff, AgentDiffLimits
from agent_platform.shared.json import canonical_json


def test_order_and_dependency_changes_are_visible():
    result = AgentConfigDiff.compare(
        {
            "config": {"skills": [{"id": "a"}, {"id": "b"}]},
            "dependency_bindings": {"model_revision": 1},
        },
        {
            "config": {"skills": [{"id": "b"}, {"id": "a"}]},
            "dependency_bindings": {"model_revision": 2},
        },
    )
    assert not result["truncated"]
    assert [row["path"] for row in result["changes"]] == [
        "/config/skills/0/id",
        "/config/skills/1/id",
        "/dependency_bindings/model_revision",
    ]


def test_null_missing_and_json_pointer_escaping():
    result = AgentConfigDiff.compare({"a/b~c": None}, {"present": None})
    removed, added = result["changes"]
    assert removed["path"] == "/a~1b~0c" and removed["operation"] == "remove"
    assert removed["before"]["exists"] and not removed["after"]["exists"]
    assert added["after"]["exists"] and added["after"]["value"] is None


def test_large_leaf_and_many_changes_are_explicitly_bounded():
    result = AgentConfigDiff.compare({"text": "x" * 10000}, {"text": "y" * 10000})
    assert result["changes"][0]["before"]["truncated"]
    assert result["changes"][0]["before"]["value"] is None
    assert result["changes"][0]["before"]["digest"]
    result = AgentConfigDiff.compare(
        {str(i): 1 for i in range(500)}, {str(i): 2 for i in range(500)}
    )
    assert len(result["changes"]) <= AgentDiffLimits.CHANGES and result["truncated"]
    assert len(canonical_json(result).encode()) < AgentDiffLimits.RESPONSE_BYTES


def test_boolean_and_number_are_distinct_json_values():
    result = AgentConfigDiff.compare({"enabled": True}, {"enabled": 1})
    assert result["changes"][0]["path"] == "/enabled"
    assert result["changes"][0]["before"]["value"] is True
    assert type(result["changes"][0]["after"]["value"]) is int
