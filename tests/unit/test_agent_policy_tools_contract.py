"""策略维护工具契约：新范围明确收权、目录真实、线上动作不能绕过分析模式。"""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from agent_platform.bootstrap.database import utcnow
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.policy_access import AgentPolicyAccess
from agent_platform.modules.agents.schemas import AgentConfig, AgentToolLimits, ResourcePermissions
from agent_platform.modules.agents.tools.components import UpsertRuleSetInput
from agent_platform.modules.agents.tools.policy_management import DeletePolicyInput
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.changes.component_schemas import UpsertRuleSetCommand
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, ExecutionContext


def analysis_claim() -> RunClaim:
    """只构造可信模式输入；此纯契约测试不声明数据库授权已验证。"""
    now = utcnow()
    return RunClaim(internal_id=1, run_id="run", attempt=1, bundle={}, inputs={}, bundle_digest="fixed",
                    context=ExecutionContext(tenant_id="tenant", actor_id="actor", run_id="run",
                        as_of_time=now, deadline=now + timedelta(minutes=1), attempt_token="fixed"),
                    mode="ANALYSIS")


def test_old_profile_has_no_tenant_maintenance_and_raw_history_is_unchanged() -> None:
    raw = AgentConfig().model_dump(mode="json")
    raw["permissions"].pop("policy_scope")
    loaded = AgentConfigLoader.load(raw)
    assert "policy_scope" not in loaded.raw["permissions"]
    assert loaded.config.permissions.policy_scope == "selected"
    assert not AgentPolicyAccess.permits(loaded.config, "unselected")
    assert loaded.config.tools.builtin == []


def test_maintenance_scope_is_separate_from_explicit_history_ids() -> None:
    config = AgentConfig(permissions=ResourcePermissions(policy_scope="tenant", policy_ids=["historical"]))
    assert AgentPolicyAccess.permits(config, "newly-created")
    assert config.permissions.policy_ids == ["historical"]
    config.permissions.policy_scope = "selected"
    assert AgentPolicyAccess.permits(config, "historical")
    assert not AgentPolicyAccess.permits(config, "newly-created")


def test_supplied_config_can_only_narrow_parent_maintenance_authority() -> None:
    fixed = AgentConfig(permissions=ResourcePermissions(policy_ids=["allowed"]))
    widened = AgentConfig(permissions=ResourcePermissions(policy_scope="tenant"))
    restricted = RuleToolGateway._restrict_config(fixed, widened)
    assert AgentPolicyAccess.permits(restricted, "allowed")
    assert not AgentPolicyAccess.permits(restricted, "foreign")
    tenant = AgentConfig(permissions=ResourcePermissions(policy_scope="tenant"))
    assert not AgentPolicyAccess.permits(RuleToolGateway._restrict_config(tenant, fixed), "foreign")


def test_real_tool_catalog_contains_46_unique_capabilities_and_fits_limits() -> None:
    entries = BuiltinToolRegistry.entries()
    assert len(entries) == 46
    assert len({item.wire_name for item in entries}) == len(entries)
    assert len(entries) <= AgentToolLimits.MAX_BUILTINS
    for name in ["rules.list_versions", "rules.list_drafts", "rules.rulesets.get", "data_operations.validate", "rules.kafka_input_sources.list", "rules.kafka_input_sources.get", "rules.kafka_inputs.preview"]:
        assert not BuiltinToolRegistry.require(name).side_effect
    assert BuiltinToolRegistry.require("data_operations.validate").family == "data_operations"
    assert BuiltinToolRegistry.require("connections.test").family == "connections"
    assert BuiltinToolRegistry.require("database.receipts.get").family == "database_receipts"


@pytest.mark.parametrize("name", ["rules.publish", "rules.rollback", "rules.delete_policy"])
def test_online_lifecycle_is_confirmed_and_analysis_is_rejected_at_real_gate(name: str) -> None:
    descriptor = BuiltinToolRegistry.require(name)
    assert descriptor.forced_interrupt and not descriptor.analysis_allowed
    with pytest.raises(DomainError) as denied:
        AgentExecutionPolicy.require(analysis_claim(), name)
    assert denied.value.code == "AGENT_ANALYSIS_TOOL_DENIED"
    assert not AgentExecutionPolicy.allows(analysis_claim(), descriptor.wire_name)


def test_delete_requires_explicit_nullable_pointer_and_never_accepts_identity() -> None:
    assert DeletePolicyInput(policy_id="policy", expected_active_version=None, reason="明确删除未发布策略")
    for value in [
        {"policy_id": "policy", "reason": "缺失期望版本"},
        {"policy_id": "policy", "expected_active_version": None, "reason": "无权限身份", "tenant_id": "forged"},
    ]:
        with pytest.raises(ValidationError):
            DeletePolicyInput.model_validate(value)


def test_tool_optional_context_fields_do_not_weaken_business_commands() -> None:
    payload = {"rule_ref": "draft", "content": {"nodes": []}}
    tool = UpsertRuleSetInput.model_validate(payload)
    assert tool.change_id == "" and tool.expected_revision is None
    with pytest.raises(ValidationError):
        UpsertRuleSetCommand.model_validate(payload)
