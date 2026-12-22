"""仅加载最新协议；拒绝旧/缺标记与不一致事实，不修改原始历史正文。"""
from copy import deepcopy

import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.runs.schemas import AgentRecoveryCommand
from agent_platform.shared.contracts import DomainError


def test_latest_loader_and_revision_copy_never_mutate_original():
    raw = AgentConfig().model_dump(mode="json")
    before = deepcopy(raw)
    loaded = AgentConfigLoader.load(raw, 4)
    cloned = AgentConfigLoader.for_new_revision(loaded.config)
    cloned.basic.scenario = "edited"
    assert loaded.raw == raw == before
    assert loaded.config.basic.scenario == "general"
    assert cloned.schema_version == 4 and cloned.prompt.protocol_version == 2


@pytest.mark.parametrize("value,column,code", [
    (None, None, "AGENT_CONFIG_INVALID"),
    ({}, None, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": 1}, 1, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": 2}, 2, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": 3}, 3, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": 9}, None, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": True}, None, "AGENT_SCHEMA_UNSUPPORTED"),
    ({"schema_version": 4}, 2, "AGENT_SCHEMA_MISMATCH"),
    ({"schema_version": 4, "prompt": {"protocol_version": 1}}, 4, "AGENT_PROMPT_UNSUPPORTED"),
])
def test_unsupported_or_inconsistent_versions_fail_without_mutating(value, column, code):
    before = deepcopy(value)
    with pytest.raises(DomainError) as error:
        AgentConfigLoader.load(value, column)
    assert error.value.code == code and value == before
    assert AgentConfigLoader.for_display(value) is None


def test_incomplete_latest_payload_is_not_padded_for_execution():
    raw = AgentConfig().model_dump(mode="json")
    raw.pop("workspace")
    with pytest.raises(DomainError) as error:
        AgentConfigLoader.load(raw)
    assert error.value.code == "AGENT_CONFIG_INVALID"


@pytest.mark.parametrize("version", [None, 1, 2, 3])
def test_raw_request_config_requires_explicit_latest_marker(version):
    raw = AgentConfig().model_dump(mode="json")
    if version is None:
        raw.pop("schema_version")
    else:
        raw["schema_version"] = version
    with pytest.raises(ValidationError):
        CreateAgentCommand.model_validate({"name": "拒绝旧请求", "config": raw})
    with pytest.raises(ValidationError):
        UpdateAgentCommand.model_validate({"expected_revision": 1, "config": raw})


def test_default_factory_has_recommended_bounded_values_and_no_implicit_grants():
    config = CreateAgentCommand(name="默认草稿").config
    assert config.execution.timeout_seconds is None
    assert config.execution.max_model_calls == 10000
    assert config.execution.max_tool_calls == 100000
    assert config.execution.max_concurrency == 1
    assert config.model.request_timeout_seconds is None and config.model.retry.max_retries == 2
    assert config.model.max_tokens == 160_000 and config.prompt.system_prompt
    assert config.memory.context_token_budget is None
    assert config.execution.max_tokens == 1000000000
    assert config == AgentConfig.for_creation()
    assert not config.skills and not config.tools.builtin and not config.tools.mcp_connections
    assert not config.permissions.policy_ids and not config.permissions.connection_ids


@pytest.mark.parametrize("section,field,maximum", [
    ("model", "max_tokens", 524_288), ("memory", "context_token_budget", 128_000),
])
def test_token_upper_bound_is_accepted_but_larger_values_are_rejected(section, field, maximum):
    raw = AgentConfig.for_creation().model_dump(mode="json")
    raw[section][field] = maximum
    assert UpdateAgentCommand.model_validate({"expected_revision": 1, "config": raw}).config
    raw[section][field] = maximum + 1
    with pytest.raises(ValidationError) as rejected:
        UpdateAgentCommand.model_validate({"expected_revision": 1, "config": raw})
    assert rejected.value.errors()[0]["loc"] == ("config", section, field)


def test_historical_omitted_budgets_keep_old_defaults_and_raw_json():
    raw = AgentConfig.for_creation().model_dump(mode="json")
    raw["model"].pop("max_tokens")
    raw["memory"].pop("context_token_budget")
    for field in ("max_tokens", "timeout_seconds", "max_model_calls", "max_tool_calls"):
        raw["execution"].pop(field)
    before = deepcopy(raw)
    loaded = AgentConfigLoader.load(raw, 4)
    assert loaded.config.model.max_tokens == 4096
    assert loaded.config.memory.context_token_budget == 16000
    assert loaded.config.execution.max_tokens == 32000
    assert loaded.config.execution.timeout_seconds == 120
    assert loaded.config.execution.max_model_calls == 10
    assert loaded.config.execution.max_tool_calls == 20
    assert raw == loaded.raw == before
    copied = AgentConfigLoader.for_new_revision(loaded.config)
    assert copied.model.max_tokens == 4096
    assert copied.memory.context_token_budget == 16000
    assert copied.execution.max_tokens == 32000
    assert copied.execution.timeout_seconds == 120
    assert copied.execution.max_model_calls == 10
    assert copied.execution.max_tool_calls == 20


@pytest.mark.parametrize("total", [32000, 256000])
def test_explicit_legacy_total_is_not_increased_when_output_is_changed(total):
    config = AgentConfig()
    config.model.max_tokens = 128000
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = total
    copied = AgentConfigLoader.for_new_revision(config)
    assert copied.model.max_tokens == 128000
    assert copied.execution.max_tokens == total
    assert copied.execution.timeout_seconds == 120
    assert copied.execution.max_model_calls == 10
    assert copied.execution.max_tool_calls == 20


@pytest.mark.parametrize("field,maximum", [
    ("timeout_seconds", 86400), ("max_model_calls", 10000),
    ("max_tool_calls", 100000), ("max_tokens", 1000000000),
])
def test_execution_caps_accept_high_bounded_values_and_reject_larger_values(field, maximum):
    raw = AgentConfig.for_creation().model_dump(mode="json")
    raw["execution"][field] = maximum
    assert UpdateAgentCommand.model_validate({"expected_revision": 1, "config": raw}).config
    raw["execution"][field] = maximum + 1
    with pytest.raises(ValidationError) as rejected:
        UpdateAgentCommand.model_validate({"expected_revision": 1, "config": raw})
    assert rejected.value.errors()[0]["loc"] == ("config", "execution", field)


@pytest.mark.parametrize("remaining", [120, 86400])
def test_recovery_retains_old_values_and_accepts_full_day(remaining):
    command = AgentRecoveryCommand(
        run_id="synthetic", expected_attempt=1, action="resume", remaining_seconds=remaining
    )
    assert command.remaining_seconds == remaining


def test_recovery_rejects_more_than_one_day():
    with pytest.raises(ValidationError):
        AgentRecoveryCommand(
            run_id="synthetic", expected_attempt=1, action="resume", remaining_seconds=86401
        )


def test_null_time_limits_are_explicit_and_legacy_missing_fields_keep_their_meaning():
    """无限由显式null表达；旧缺字段或有限值不能因新建默认而被改写。"""
    from agent_platform.bootstrap.config import Settings
    from agent_platform.modules.agents.model_limits import ModelRequestLimits

    raw = AgentConfig.for_creation().model_dump(mode="json")
    assert raw["model"]["request_timeout_seconds"] is None
    assert raw["execution"]["timeout_seconds"] is None
    before = deepcopy(raw)
    loaded = AgentConfigLoader.load(raw)
    ModelRequestLimits.require(loaded.config, Settings(agent_model_request_timeout_max_seconds=1))
    assert loaded.raw == before and raw == before
    missing = deepcopy(raw)
    del missing["model"]["request_timeout_seconds"]
    del missing["execution"]["timeout_seconds"]
    legacy = AgentConfigLoader.load(missing).config
    assert legacy.model.request_timeout_seconds == 30
    assert legacy.execution.timeout_seconds == 120
    with pytest.raises(DomainError, match="部署硬上限"):
        ModelRequestLimits.require(legacy, Settings(agent_model_request_timeout_max_seconds=1))
