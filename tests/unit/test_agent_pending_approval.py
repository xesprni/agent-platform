"""人工确认卡片保留整批工具，显示参数时脱敏并标识预览边界。"""

from agent_platform.modules.agents.approval_binding import pending_approval


def test_pending_approval_projects_all_actions_without_changing_the_paused_inputs():
    args = {"token": "secret-token", "body": "x" * 5000}
    payload = {"interrupts": [
        {"action_requests": [
            {"name": "rules_publish", "args": {"change_id": "change"}},
            {"name": "mcp_one", "args": args, "description": "来自 SDK 的非展示字段"},
        ]},
        {"action_requests": [{"name": "legacy_tool", "args": {}}]},
    ]}
    card = pending_approval(2, payload, {"mcp_one": {"name": "导出清单"}})
    assert card.attempt == 2
    publish, remote, legacy = card.actions
    assert publish.name == "rules_publish" and "发布" in publish.description
    assert publish.args == {"change_id": "change"}
    assert remote.name == "mcp_one" and remote.description == "调用 MCP 工具 导出清单"
    assert remote.args_truncated and remote.args["token"] == "[REDACTED]"
    assert args["token"] == "secret-token" and len(args["body"]) == 5000
    assert legacy.name == "legacy_tool" and legacy.description is None


def test_pending_approval_with_incomplete_historical_details_avoids_partial_action_list():
    payload = {"interrupts": [{"action_requests": [
        {"name": "rules_publish", "args": {}}, {"name": "legacy_tool"},
    ]}]}
    assert pending_approval(1, payload, None).actions == []
    assert pending_approval(1, None, None).actions == []
