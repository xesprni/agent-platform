"""Skill 管理契约：旧配置不扩权、显式范围交集与严格工具参数。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.schemas import AgentConfig, SkillResourceScope
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.agents.tools.skills import (
    SKILL_TOOL_SCHEMAS,
    DeleteSkillInput,
    GetSkillInput,
    ListSkillsInput,
    SkillToolNames,
    SkillToolPermissions,
    UpdateSkillInput,
)
from agent_platform.modules.identity.schemas import Permission


def test_old_config_is_not_rewritten_and_skill_binding_is_not_management_scope() -> None:
    raw = AgentConfig().model_dump(mode="json")
    raw["permissions"].pop("skill_scope")
    raw["skills"] = [{"skill_id": "bound", "revision": 1, "enabled": True}]
    loaded = AgentConfigLoader.load(raw)
    assert "skill_scope" not in raw["permissions"]
    assert "skill_scope" not in loaded.raw["permissions"]
    assert not loaded.config.permissions.skill_scope.permits("bound")


def test_intersection_never_widens_fixed_scope() -> None:
    selected = SkillResourceScope(skill_ids=["a", "b"])
    narrowed = SkillResourceScope(skill_ids=["b", "c"])
    tenant = SkillResourceScope(mode="tenant")
    assert selected.intersect(tenant).skill_ids == ["a", "b"]
    assert selected.intersect(narrowed).skill_ids == ["b"]
    assert tenant.intersect(narrowed).skill_ids == ["b", "c"]
    assert tenant.intersect(tenant).mode == "tenant"
    assert not selected.intersect(SkillResourceScope()).permits("a")


@pytest.mark.parametrize("value", [
    {"mode": "selected", "skill_ids": ["a", "a"]},
    {"mode": "selected", "skill_ids": [""]},
    {"mode": "tenant", "skill_ids": ["a"]},
    {"mode": "tenant", "tenant_id": "forged"},
])
def test_invalid_scopes_are_rejected(value) -> None:
    with pytest.raises(ValidationError):
        SkillResourceScope.model_validate(value)


def test_catalog_has_real_skill_tools_and_correct_permissions() -> None:
    items = [item for item in BuiltinToolRegistry.entries() if item.family == "skills"]
    assert {item.name for item in items} == set(SKILL_TOOL_SCHEMAS)
    assert len(items) == 6
    assert all(item.wire_name.startswith("skills_") for item in items)
    assert set(SkillToolPermissions.required(SkillToolNames.GET)) == {Permission.READ}
    assert set(SkillToolPermissions.required(SkillToolNames.UPDATE)) == {Permission.READ, Permission.EDIT}
    assert {item.name for item in items if item.side_effect} == SkillToolPermissions.MUTATING


def test_tool_inputs_require_cas_and_never_accept_trusted_context() -> None:
    for payload in [{"skill_id": "a", "tenant_id": "foreign"}, {"skill_id": "a", "actor_id": "forged"}]:
        with pytest.raises(ValidationError):
            GetSkillInput.model_validate(payload)
    with pytest.raises(ValidationError):
        UpdateSkillInput(skill_id="a", content="new")
    with pytest.raises(ValidationError):
        DeleteSkillInput(skill_id="a", expected_revision=1, reason="x")
    with pytest.raises(ValidationError):
        ListSkillsInput(limit=101)
    update = UpdateSkillInput(skill_id="a", expected_revision=1, content="new")
    assert "files" not in update.model_dump(exclude_unset=True)
