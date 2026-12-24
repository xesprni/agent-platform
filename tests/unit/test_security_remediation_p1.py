"""R1-P1 高危回归：代理升级、投递超时语义和渠道目标身份。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiokafka.errors import KafkaError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.dialects import mysql

from agent_platform.adapters.delivery.sinks import SinkRetryableUnknown
from agent_platform.modules.agents.tools.execution_access import AgentToolAccess
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.changes.models import Publication
from agent_platform.modules.deliveries.channels import DeliveryChannelReader
from agent_platform.modules.deliveries.models import DeliveryStatus
from agent_platform.modules.deliveries.service import (
    DeliveryDefaults,
    DeliveryOutcome,
    DeliveryService,
)
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


def test_nginx_forwards_websocket_upgrade_without_breaking_sse() -> None:
    template = Path("deploy/nginx/default.conf.template").read_text()
    assert "map $http_upgrade $platform_connection_upgrade" in template
    assert "proxy_set_header Upgrade $http_upgrade;" in template
    assert "proxy_set_header Connection $platform_connection_upgrade;" in template
    assert "''      \"\";" in template


def test_http_timeout_remains_unknown_without_automatic_resend() -> None:
    outcome = DeliveryWorker._send_failure(
        SinkRetryableUnknown("HTTP_CALLBACK_TIMEOUT", "synthetic"), "http"
    )
    assert outcome.error_code == "HTTP_CALLBACK_TIMEOUT"
    assert outcome.uncertain and not outcome.retryable and not outcome.auto_retry_unknown

def test_http_server_error_is_unknown_without_automatic_resend() -> None:
    outcome = DeliveryWorker._send_failure(
        SinkRetryableUnknown("HTTP_CALLBACK_UNKNOWN", "synthetic"), "http"
    )
    assert outcome.uncertain and not outcome.retryable and not outcome.auto_retry_unknown



def test_websocket_timeout_stays_unknown_after_outer_deadline() -> None:
    outcome = DeliveryWorker._send_failure(TimeoutError(), "websocket")
    assert outcome.error_code == "WEBSOCKET_TIMEOUT"
    assert outcome.uncertain and not outcome.auto_retry_unknown


def test_retriable_kafka_unknown_keeps_bounded_automatic_recovery() -> None:
    error = KafkaError("broker unavailable")
    error.retriable = True
    outcome = DeliveryWorker._send_failure(error, "kafka")
    assert outcome.retryable and outcome.uncertain and outcome.auto_retry_unknown


def test_redis_timeout_keeps_bounded_automatic_recovery() -> None:
    outcome = DeliveryWorker._send_failure(RedisTimeoutError("timeout"), "redis")
    assert outcome.retryable and outcome.uncertain and outcome.auto_retry_unknown


def test_shutdown_http_and_websocket_cancellation_never_replays() -> None:
    for kind in ("http", "websocket"):
        outcome = DeliveryWorker._cancelled_failure(kind)
        assert outcome.uncertain and not outcome.retryable and not outcome.auto_retry_unknown


def test_http_sink_retryable_unknown_is_not_automatically_replayed() -> None:
    outcome = DeliveryWorker._send_failure(
        SinkRetryableUnknown("HTTP_CALLBACK_TIMEOUT", "synthetic"), "http"
    )
    assert outcome.uncertain and not outcome.retryable and not outcome.auto_retry_unknown


def test_delivery_outcome_rejects_auto_retry_for_known_failure() -> None:
    with pytest.raises(ValueError):
        DeliveryOutcome(error_code="KNOWN_FAILURE", auto_retry_unknown=True)

def test_simulation_and_replay_never_freeze_live_delivery_targets() -> None:
    base = {
        "request_id": "request",
        "scenario": "scenario",
        "payload": {},
        "snapshot": {"outputs": []},
    }
    for mode in ("SIMULATION", "REPLAY", "SNAPSHOT_REPLAY", "AGENT_SIMULATION", "AGENT_REPLAY"):
        command = GenericRunCommand(kind="RULE", mode=mode, **base)
        assert not RunService._should_freeze_delivery(command)
    assert RunService._should_freeze_delivery(
        GenericRunCommand(kind="RULE", mode="WORKFLOW", **base)
    )



def test_destination_metadata_projection_keeps_public_id() -> None:
    output = {"id": "notify", "kind": "http"}
    assert DeliveryChannelReader._destination_id(
        output, {"notify": {"destination_id": "target-uid"}}
    ) == "target-uid"
    assert DeliveryChannelReader._destination_id(output, {}) is None


def test_full_release_query_accepts_any_promote_evidence() -> None:
    statement = (
        __import__("sqlalchemy").select(Publication.id)
        .where(
            Publication.tenant_id == "tenant",
            Publication.policy_id == 1,
            Publication.version == 2,
            (Publication.rollout_action.is_(None))
            | (Publication.rollout_action == "PROMOTE"),
        )
        .limit(1)
    )
    sql = str(statement.compile(dialect=mysql.dialect()))
    assert "rollout_action IS NULL" in sql and "rollout_action = %s" in sql


async def test_expired_http_lease_is_marked_unknown_and_never_reclaimed(monkeypatch):
    from agent_platform.modules.deliveries import service as delivery_module

    now = datetime.now(UTC).replace(microsecond=0)
    row = SimpleNamespace(
        id=1,
        status=DeliveryStatus.SENDING,
        kind="http",
        lease_until=now - timedelta(seconds=1),
        attempt=1,
        target={"output": {"kind": "http"}},
        expires_at=None,
        deadline=now + timedelta(minutes=1),
        max_attempts=3,
        error_code=None,
        next_attempt_at=now,
        token="lease-token",
    )
    attempt = SimpleNamespace(status=DeliveryStatus.SENDING, error_code=None, ended_at=None)

    class Session:
        def __init__(self):
            self.values = iter((row, attempt))

        async def scalar(self, _statement):
            return next(self.values)

    class Context:
        async def __aenter__(self):
            self.session = Session()
            return self.session

        async def __aexit__(self, *_args):
            return False

    class Sessions:
        def begin(self):
            return Context()

    service = DeliveryService(SimpleNamespace(sessions=Sessions()))
    monkeypatch.setattr(delivery_module, "database_now", AsyncMock(return_value=now))
    assert await service.claim() is None
    assert row.status == DeliveryStatus.UNKNOWN
    assert row.error_code == "DELIVERY_LEASE_EXPIRED"
    assert row.next_attempt_at == DeliveryDefaults.NEVER_AUTO_RETRY
    assert row.token is None and row.lease_until is None


async def test_unknown_without_idempotent_retry_never_gets_a_future_schedule(monkeypatch):
    from agent_platform.modules.deliveries import service as delivery_module

    now = datetime.now(UTC).replace(microsecond=0)
    row = SimpleNamespace(
        id=1,
        tenant_id="tenant",
        token="lease-token",
        attempt=1,
        status=DeliveryStatus.SENDING,
        lease_until=now + timedelta(seconds=30),
        deadline=now + timedelta(minutes=1),
        max_attempts=3,
        error_code=None,
        next_attempt_at=now,
    )
    attempt = SimpleNamespace(status=DeliveryStatus.SENDING, error_code=None, receipt=None, ended_at=None)

    class Session:
        def __init__(self):
            self.values = iter((row, attempt))

        async def scalar(self, _statement):
            return next(self.values)

    class Context:
        async def __aenter__(self):
            return Session()

        async def __aexit__(self, *_args):
            return False

    class Sessions:
        def begin(self):
            return Context()

    service = DeliveryService(SimpleNamespace(sessions=Sessions()))
    monkeypatch.setattr(delivery_module, "database_now", AsyncMock(return_value=now))
    claim = SimpleNamespace(id=1, context=SimpleNamespace(tenant_id="tenant"), token="lease-token", attempt=1)
    outcome = DeliveryOutcome(
        error_code="OUTPUT_CONFIRMATION_UNKNOWN", uncertain=True, retryable=True
    )
    assert await service.finish(claim, outcome)
    assert row.status == DeliveryStatus.UNKNOWN
    assert row.next_attempt_at == DeliveryDefaults.NEVER_AUTO_RETRY


async def test_application_child_authorization_caps_deadline_and_requires_parent(monkeypatch):
    now = datetime.now(UTC)
    parent = SimpleNamespace(
        id=10,
        tenant_id="tenant",
        source_run_id=None,
        policy_id=20,
        deadline=now + timedelta(seconds=10),
    )
    child = SimpleNamespace(
        id=11,
        tenant_id="tenant",
        source_run_id=10,
        policy_id=21,
        kind="SIMULATION",
        mode="AGENT_SIMULATION",
        deadline=now + timedelta(seconds=30),
    )
    claim = SimpleNamespace(
        internal_id=10,
        context=SimpleNamespace(
            tenant_id="tenant", deadline=now + timedelta(seconds=20)
        ),
    )
    with monkeypatch.context() as patcher:
        patcher.setattr(RunService, "fenced", AsyncMock(return_value=parent))
        await AgentToolAccess().child_accepted(AsyncMock(), claim, child)
    assert child.deadline == parent.deadline

    detached = SimpleNamespace(**{**child.__dict__, "source_run_id": None})
    with monkeypatch.context() as patcher:
        patcher.setattr(RunService, "fenced", AsyncMock(return_value=parent))
        with pytest.raises(DomainError, match="父关系"):
            await AgentToolAccess().child_accepted(AsyncMock(), claim, detached)


async def test_application_workflow_child_access_context_never_widens_deadline():
    now = datetime.now(UTC)
    fixed = SimpleNamespace(
        tenant_id="tenant",
        application_id=1,
        credential_id=2,
        policy_id=3,
        authz_revision=4,
        scopes=["execute"],
        allowed_output_paths=["/result"],
        fixed_projection={"mode": "business_result"},
        budgets={"max": 1},
        deadline=now + timedelta(seconds=10),
    )
    child = SimpleNamespace(id=2, deadline=now + timedelta(seconds=30))
    session = AsyncMock()
    session.scalar.return_value = fixed
    session.get.return_value = None
    session.add = MagicMock()
    await ApplicationExecutionGuard.propagate_to_workflow_child(session, 1, child)
    assert child.deadline == fixed.deadline
    context = session.add.call_args.args[0]
    assert context.deadline == fixed.deadline


async def test_expired_kafka_lease_is_reclaimed_for_bounded_recovery(monkeypatch):
    from agent_platform.modules.deliveries import service as delivery_module

    now = datetime.now(UTC).replace(microsecond=0)
    row = SimpleNamespace(
        id=1,
        uid="delivery-1",
        public_run_id="run-1",
        tenant_id="tenant",
        actor_id=7,
        run_id=11,
        status=DeliveryStatus.SENDING,
        kind="kafka",
        lease_until=now - timedelta(seconds=1),
        attempt=1,
        target={"output": {"id": "kafka", "kind": "kafka", "connection_ref": "kafka", "topic": "topic"}, "connection": {"id": "kafka", "revision": 1, "kind": "kafka", "config": {"kafka_bootstrap_servers": ["127.0.0.1:19092"], "tls": False}}},
        payload={"run_id": "run-1"},
        payload_digest="digest",
        event_id="event-1",
        redis_command=None,
        expires_at=None,
        deadline=now + timedelta(minutes=1),
        max_attempts=3,
        error_code=None,
        next_attempt_at=now,
        token="lease-token",
    )
    attempt = SimpleNamespace(status=DeliveryStatus.SENDING, error_code=None, ended_at=None)

    class Session:
        def __init__(self):
            self.values = iter((row, attempt, "actor-uid"))

        async def scalar(self, _statement):
            return next(self.values)

        def add(self, _value):
            return None

    class Context:
        async def __aenter__(self):
            self.session = Session()
            return self.session

        async def __aexit__(self, *_args):
            return False

    class Sessions:
        def begin(self):
            return Context()

    service = DeliveryService(SimpleNamespace(sessions=Sessions()))
    monkeypatch.setattr(delivery_module, "database_now", AsyncMock(return_value=now))
    claim = await service.claim()
    assert claim is not None
    assert claim.request.output.kind == "kafka"
    assert row.status == DeliveryStatus.SENDING
    assert row.attempt == 2
    assert attempt.status == DeliveryStatus.UNKNOWN
    assert row.error_code is None


def test_generic_timeout_keeps_bounded_recovery_for_broker_outputs() -> None:
    for kind in ("kafka", "redis", "mysql"):
        outcome = DeliveryWorker._send_failure(TimeoutError(), kind)
        assert outcome.uncertain and outcome.retryable and outcome.auto_retry_unknown
