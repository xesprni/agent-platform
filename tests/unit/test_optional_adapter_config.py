"""可选适配默认关闭，缺少身份/范围时不能启动半配置入口。"""

import pytest
from pydantic import SecretStr, ValidationError

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.entrypoints.mcp.config import MCPSettings


def test_optional_adapters_default_disabled():
    assert not KafkaSettings(_env_file=None).enabled
    assert not MCPSettings(_env_file=None).enabled


def test_enabled_kafka_requires_identity_scope_and_lease_budget():
    with pytest.raises(ValidationError):
        KafkaSettings(_env_file=None, enabled=True)
    with pytest.raises(ValidationError):
        KafkaSettings(
            _env_file=None,
            enabled=True,
            bootstrap_servers=["localhost:9092"],
            input_topic="events",
            service_token=SecretStr("test"),
        )
    with pytest.raises(ValidationError):
        KafkaSettings(
            _env_file=None,
            enabled=True,
            bootstrap_servers=["localhost:9092"],
            output_topic="results",
            service_token=SecretStr("test"),
            delivery_lease_seconds=10,
            request_timeout_ms=10000,
        )


def test_enabled_mcp_requires_explicit_resource_url():
    with pytest.raises(ValidationError):
        MCPSettings(_env_file=None, enabled=True)
    with pytest.raises(ValidationError):
        MCPSettings(_env_file=None, enabled=True, public_url="https://review.example.com/anything")
    assert MCPSettings(
        _env_file=None, enabled=True, public_url="https://review.example.com/mcp"
    ).enabled
