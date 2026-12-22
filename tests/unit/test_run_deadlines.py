"""无限Agent父期限与有限操作时限的契约边界。"""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agent_platform.adapters.connectors.base import bounded_timeout, remaining_seconds
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.shared.contracts import DomainError, ExecutionContext


@pytest.mark.parametrize("kind", ["RULE", "SCHEDULE", "REPLAY", "SIMULATION"])
def test_only_agent_accepts_explicit_unlimited_deadline(kind):
    with pytest.raises(ValidationError):
        GenericRunCommand(
            kind=kind,
            request_id="case",
            scenario="case",
            payload={},
            snapshot={},
            deadline_seconds=None,
        )


def test_legacy_default_remains_finite_and_agent_can_opt_into_unlimited():
    base = {
        "kind": "AGENT",
        "request_id": "case",
        "scenario": "case",
        "payload": {},
        "snapshot": {},
    }
    assert GenericRunCommand.model_validate(base).deadline_seconds == 120
    assert (
        GenericRunCommand.model_validate({**base, "deadline_seconds": None}).deadline_seconds
        is None
    )


@pytest.mark.parametrize("unlimited", [True, False])
def test_operation_timeout_survives_parent_without_shorter_deadline(unlimited):
    deadline = None if unlimited else datetime.now(UTC) + timedelta(seconds=60)
    context = ExecutionContext(
        tenant_id="tenant",
        actor_id="actor",
        run_id="run",
        deadline=deadline,
        as_of_time=datetime.now(UTC),
        attempt_token="token",
    )
    assert bounded_timeout(context, 0.1) == 0.1
    if deadline is None:
        assert remaining_seconds(context) is None


def test_expired_parent_still_rejects_before_operation():
    context = ExecutionContext(
        tenant_id="tenant",
        actor_id="actor",
        run_id="run",
        deadline=datetime.now(UTC) - timedelta(seconds=1),
        as_of_time=datetime.now(UTC),
        attempt_token="token",
    )
    with pytest.raises(DomainError) as expired:
        bounded_timeout(context, 10)
    assert expired.value.code == "DEADLINE_EXCEEDED"


def test_resuming_application_run_cannot_extend_fixed_deadline() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC).replace(tzinfo=None)
    fixed = now + timedelta(seconds=60)
    from agent_platform.modules.runs.service import RunService

    assert RunService._resume_deadline(now, 120, fixed) == fixed
    assert RunService._resume_deadline(now, 30, fixed) == now + timedelta(seconds=30)
    assert RunService._resume_deadline(now, None, fixed) == fixed
