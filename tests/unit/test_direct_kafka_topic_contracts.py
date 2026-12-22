"""直接 Kafka 配置只接受公开 Broker 地址和有界 SASL 凭据。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.kafka_triggers.direct_schemas import KafkaConnectionInput


@pytest.mark.parametrize(
    "address",
    [
        "https://broker:9092",
        "user:pass@broker:9092",
        "broker",
        "broker:0",
        "broker:65536",
        "broker:9092/path",
        "broker:abc",
    ],
)
def test_invalid_broker_addresses_are_rejected(address):
    with pytest.raises(ValidationError):
        KafkaConnectionInput(bootstrap_servers=[address])


def test_broker_addresses_and_sasl_are_separate_and_bounded():
    configured = KafkaConnectionInput(
        bootstrap_servers=["broker:9092", "[::1]:9093"],
        security_protocol="SASL_SSL",
        credential={"username": "user", "password": "password"},
    )
    assert configured.config().kafka_bootstrap_servers == ["broker:9092", "[::1]:9093"]
    assert "password" not in repr(configured)
    with pytest.raises(ValidationError):
        KafkaConnectionInput(
            bootstrap_servers=["broker:9092"],
            credential={"username": "user", "password": "password"},
        )
