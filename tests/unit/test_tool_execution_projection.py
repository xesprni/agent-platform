"""共享工具投影保留授权交集，不携带模型、会话或隐式管理权限。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tool_contracts import (
    ListResourceScope,
    SkillResourceScope,
    ToolBindings,
    ToolConfiguration,
)
from agent_platform.modules.agents.tools.execution_access import tool_configuration
from agent_platform.modules.agents.tools.rules import RuleToolGateway


def test_agent_projection_is_isolated_and_only_contains_tool_authority() -> None:
    config = AgentConfig(tools=ScopedToolOptions(builtin=["skills.get"]),
        permissions=ResourcePermissions(skill_scope=SkillResourceScope(skill_ids=["skill-a"])))
    projected = tool_configuration(config)
    assert set(projected.model_dump()) == {"tools", "permissions"}
    projected.tools.builtin.clear()
    projected.permissions.skill_scope.skill_ids.append("foreign")
    assert config.tools.builtin == ["skills.get"]
    assert config.permissions.skill_scope.skill_ids == ["skill-a"]


def test_policy_tool_projection_does_not_need_agent_profile_or_model() -> None:
    fixed = ToolConfiguration(tools=ToolBindings(builtin=["rules.get"]),
        permissions=ResourcePermissions(policy_ids=["allowed"], connection_ids=["connection"],
            list_scope=ListResourceScope(list_ids=["list-a"])))
    requested = ToolConfiguration(tools=ToolBindings(builtin=["rules.get"]),
        permissions=ResourcePermissions(policy_scope="tenant", connection_ids=["foreign"],
            list_scope=ListResourceScope(mode="tenant")))
    restricted = RuleToolGateway._restrict_config(fixed, requested)
    assert restricted.permissions.policy_scope == "selected"
    assert restricted.permissions.policy_ids == ["allowed"]
    assert restricted.permissions.connection_ids == []
    assert restricted.permissions.list_scope.list_ids == ["list-a"]
    assert fixed.permissions.connection_ids == ["connection"]


def test_skill_binding_is_not_a_management_grant() -> None:
    config = AgentConfig()
    config.skills = []
    assert tool_configuration(config).permissions.skill_scope.skill_ids == []
    with pytest.raises(ValidationError):
        ToolConfiguration.model_validate({"tools": {}, "profile_id": "forged"})
