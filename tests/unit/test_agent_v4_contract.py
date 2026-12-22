"""v4 显式字段与安全 Skill 投影，不把默认值写入旧原始身份。"""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.schemas import AgentConfig, CreateAgentCommand
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.shared.contracts import DomainError


def test_v4_requires_explicit_contract_and_inherits_model_budget():
    config = CreateAgentCommand(name="新协议").config
    assert config.schema_version == 4 and config.prompt.protocol_version == 2
    assert config.model.request_timeout_seconds is None
    raw = config.model_dump(mode="json")
    for key in ("workspace", "tools", "execution"):
        missing = deepcopy(raw)
        missing.pop(key)
        with pytest.raises(ValidationError):
            AgentConfig.model_validate(missing)
    old = deepcopy(raw)
    old["schema_version"] = 3
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(old)
    conflicting = deepcopy(raw)
    conflicting["memory"].update(enabled=False, cross_thread=True)
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(conflicting)


@pytest.mark.parametrize("version", [1, 2, 3])
def test_old_raw_loader_rejects_without_rewriting_history(version):
    raw = {"schema_version": version}
    before = deepcopy(raw)
    with pytest.raises(DomainError) as error:
        AgentConfigLoader.load(raw)
    assert error.value.code == "AGENT_SCHEMA_UNSUPPORTED"
    assert raw == before


def test_skill_sources_order_names_and_body_are_fixed_without_mutating_input():
    raw = [
        {"id": "z-last", "content": "固定正文"},
        {"id": "a-first", "content": "---\nname: analyst\ndescription: 工作方法\n---\n原文"},
    ]
    before = deepcopy(raw)
    plan = SkillPresentationPlan.create(raw)
    assert plan.sources == ["/skills/z-last/", "/skills/a-first/"]
    assert plan.skills[0].path == "/skills/z-last/skill-z-last/SKILL.md"
    assert "name: skill-z-last\n" in plan.skills[0].content
    assert plan.skills[1].path == "/skills/a-first/analyst/SKILL.md"
    assert plan.skills[1].content == before[1]["content"] and raw == before


@pytest.mark.parametrize(
    "header",
    [
        "name: ../outside\ndescription: x",
        "name: A\ndescription: x",
        "name: safe\ndescription: &a x\nother: *a",
        "name: safe\ndescription: !!python/object/apply:os.system ['x']",
        "name: 123\ndescription: x",
    ],
)
def test_skill_unsafe_frontmatter_rejected(header):
    with pytest.raises(DomainError) as error:
        SkillPresentationPlan.create([{"id": "safe-id", "content": f"---\n{header}\n---\n正文"}])
    assert error.value.code == "AGENT_SKILL_INVALID"


def test_skill_sdk_duplicate_name_rejected():
    content = "---\nname: same\ndescription: 工作方法\n---\n正文"
    with pytest.raises(DomainError) as error:
        SkillPresentationPlan.create(
            [{"id": "first", "content": content}, {"id": "second", "content": content}]
        )
    assert error.value.code == "AGENT_SKILL_DUPLICATE"
