"""Credentials stay bound to the remote endpoint they were verified against."""

from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.schemas import ConnectionConfig


def test_connection_credential_endpoint_changes_when_remote_host_changes() -> None:
    original = ConnectionConfig(host="db.internal", port=5432, database="review")
    moved = original.model_copy(update={"host": "db.attacker.invalid"})

    assert ConnectionService._credential_endpoint("postgresql", original) != ConnectionService._credential_endpoint(
        "postgresql", moved
    )


def test_connection_credential_endpoint_ignores_pool_tuning_changes() -> None:
    original = ConnectionConfig(base_url="https://api.internal", pool_size=5)
    tuned = original.model_copy(update={"pool_size": 20, "read_timeout_seconds": 30})

    assert ConnectionService._credential_endpoint("http", original) == ConnectionService._credential_endpoint(
        "http", tuned
    )


def test_kafka_credential_endpoint_tracks_broker_and_auth_protocol() -> None:
    original = ConnectionConfig(
        kafka_bootstrap_servers=["broker-a:9092"],
        kafka_security_protocol="SASL_SSL",
        kafka_sasl_mechanism="PLAIN",
    )
    moved = original.model_copy(update={"kafka_bootstrap_servers": ["broker-b:9092"]})
    changed_auth = original.model_copy(update={"kafka_sasl_mechanism": "SCRAM-SHA-512"})

    assert ConnectionService._credential_endpoint("kafka", original) != ConnectionService._credential_endpoint(
        "kafka", moved
    )
    assert ConnectionService._credential_endpoint("kafka", original) != ConnectionService._credential_endpoint(
        "kafka", changed_auth
    )
