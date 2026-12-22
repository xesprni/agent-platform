"""名单工具契约：旧配置不扩权、范围明确、模型不能提供可信身份。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.schemas import AgentConfig, ListResourceScope
from agent_platform.modules.agents.tools.lists import (
    LIST_TOOL_SCHEMAS,
    MatchListInput,
)
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.shared.contracts import DomainError


def test_existing_profile_raw_body_gets_no_new_list_authority() -> None:
    raw = AgentConfig().model_dump(mode="json")
    raw["permissions"].pop("list_scope")
    loaded = AgentConfigLoader.load(raw)
    assert "list_scope" not in loaded.raw["permissions"]
    assert "list_scope" not in raw["permissions"]
    assert loaded.config.permissions.list_scope.mode == "selected"
    assert not loaded.config.permissions.list_scope.permits("unselected")


def test_selected_and_tenant_scopes_have_explicit_meaning() -> None:
    selected = ListResourceScope(list_ids=["allowed"])
    assert selected.permits("allowed")
    assert not selected.permits("other")
    assert ListResourceScope(mode="tenant").permits("newly-created")
    for value in [
        {"mode": "selected", "list_ids": ["same", "same"]},
        {"mode": "tenant", "list_ids": ["ambiguous"]},
        {"mode": "selected", "list_ids": [""]},
        {"mode": "tenant", "tenant_id": "forged"},
    ]:
        with pytest.raises(ValidationError):
            ListResourceScope.model_validate(value)


def test_retired_list_tools_are_not_registered() -> None:
    assert not any(item.name.startswith("lists.") for item in BuiltinToolRegistry.entries())
    for name in LIST_TOOL_SCHEMAS:
        with pytest.raises(DomainError) as error:
            BuiltinToolRegistry.require(name)
        assert error.value.code == "AGENT_TOOL_DENIED"


def test_match_input_never_accepts_tenant_or_arbitrary_schema_binding() -> None:
    assert MatchListInput(list_id="list", values={"merchant": "a", "device": "b"})
    for forbidden in [{"tenant_id": "other"}, {"actor_id": "forged"}, {"binding": {}}]:
        with pytest.raises(ValidationError):
            MatchListInput.model_validate({"list_id": "list", "values": {}, **forbidden})
