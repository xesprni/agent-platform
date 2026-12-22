"""策略目标的公开码不能替代执行事实；模型查找与固定依赖丢失必须区分。"""

import json

import pytest

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.shared.contracts import DomainError, InputRejectedError


@pytest.mark.parametrize("code", ["POLICY_NOT_FOUND", "VERSION_NOT_FOUND"])
def test_fixed_target_failure_is_not_restored_by_legacy_code_allowlist(code: str) -> None:
    """固定对象损坏即使沿用404公开码，也不能由兼容白名单恢复整轮。"""
    error = DomainError(code, "固定执行事实不存在", 404)
    assert RecoverableToolErrors.message(error, name="rules_get", tool_call_id="fixed-target") is None


@pytest.mark.parametrize("code", ["POLICY_NOT_FOUND", "VERSION_NOT_FOUND"])
def test_explicit_target_lookup_keeps_source_feedback_and_call_identity(code: str) -> None:
    """明确模型目标查找由来源类型授予反馈，保留相同公开码与原调用ID。"""
    error = InputRejectedError(code, "模型所选目标不存在", 404, correction="从授权目录核对明确目标")
    message = RecoverableToolErrors.message(error, name="rules_get", tool_call_id="explicit-target")
    assert message is not None and message.status == "error"
    assert message.tool_call_id == "explicit-target"
    content = json.loads(str(message.content))["error"]
    assert content["code"] == code and content["next_action"] == error.correction
