"""厂商协议边界、官方端点识别和旧模型连接的兼容投影。"""

import pytest

from agent_platform.modules.agents.model_providers import (
    CUSTOM,
    PRESETS,
    credential_target,
    inferred_preset,
    public_model_config,
    validate_model_preset,
)
from agent_platform.shared.contracts import DomainError


def test_catalog_covers_protocols_and_requires_instance_endpoints():
    assert len(PRESETS) >= 20
    for provider_id, preset in PRESETS.items():
        if provider_id == CUSTOM:
            assert preset.base_url is None
            continue
        assert preset.docs_url.startswith("https://")
        assert preset.console_url.startswith("https://")
        assert preset.auth_hint and preset.model_hint
        if preset.base_url is not None:
            assert preset.base_url.startswith("https://") and "{" not in preset.base_url
            assert inferred_preset(None, preset.provider, preset.base_url + "/") == provider_id
    assert PRESETS["bedrock"].base_url is None and PRESETS["azure"].base_url is None
    assert PRESETS["anthropic"].provider == "anthropic"


def test_legacy_catalog_projection_never_mutates_a_frozen_revision():
    config = {"base_url": "https://api.openai.com/v1", "provider": "openai-compatible"}
    assert public_model_config(config) == {**config, "preset_id": "openai"}
    assert "preset_id" not in config
    assert inferred_preset(None, "anthropic", config["base_url"]) == CUSTOM
    assert inferred_preset(None, "openai", "https://api.openai.com.example/v1") == CUSTOM
    assert inferred_preset("custom", "openai", config["base_url"]) == CUSTOM


@pytest.mark.parametrize(
    ("selected", "provider", "url"),
    [
        ("absent", "openai", "https://test.invalid/v1"),
        ("anthropic", "openai", "https://test.invalid/v1"),
        ("anthropic", "anthropic", "https://test.invalid"),
        ("openrouter", "anthropic", "https://test.invalid/v1"),
    ],
)
def test_invalid_preset_or_protocol_is_rejected(selected, provider, url):
    with pytest.raises(DomainError):
        validate_model_preset({"preset_id": selected, "provider": provider, "base_url": url})


def test_credential_target_covers_protocol_scheme_host_and_port():
    original = {"provider": "openai-compatible", "base_url": "https://test.invalid:443/v1"}
    same = credential_target(original)
    assert same == credential_target(original | {"base_url": "https://TEST.invalid/alternative/v1"})
    for change in [
        {"provider": "anthropic"},
        {"base_url": "http://test.invalid/v1"},
        {"base_url": "https://test.invalid:444/v1"},
        {"base_url": "https://other.invalid/v1"},
    ]:
        assert same != credential_target(original | change)
