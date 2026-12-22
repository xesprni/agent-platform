"""用合成运行验证检查证据的拒绝契约，授权查询返回值由替身提供。"""

import json
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from sqlalchemy.engine import ScalarResult
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.changes.checks import (
    CheckEvidence,
    CheckRequirements,
    EvidenceChecker,
    FixedSample,
)
from agent_platform.modules.changes.models import Change
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError, InputRejectedError

RUN_ID = str(UUID(int=1))
SECOND_RUN_ID = str(UUID(int=2))
SOURCE_ID = str(UUID(int=3))


@pytest.fixture
def candidate() -> Change:
    return Change(id=1, policy_id=2, revision=1, content_digest="a" * 64)


@pytest.fixture
def reader() -> Actor:
    return Actor(
        id=str(UUID(int=4)),
        internal_id=1,
        tenant_id="evidence-unit",
        username="reader",
        permissions=frozenset({Permission.DATA_READ}),
    )


@pytest.mark.parametrize(
    "evidence,run_kinds,expected_error",
    [
        pytest.param(
            CheckEvidence(fixed_sample_runs={"unknown": RUN_ID}),
            ["SIMULATION"],
            ("UNKNOWN_FIXED_SAMPLE", 400, "证据引用了策略未定义的固定样例"),
            id="unknown-sample",
        ),
        pytest.param(
            CheckEvidence(fixed_sample_runs={"defined": RUN_ID}),
            ["SIMULATION"],
            ("CHECK_EVIDENCE_MISMATCH", 409, "模拟输入不属于指定固定样例"),
            id="wrong-sample-input",
        ),
        pytest.param(
            CheckEvidence(replay_run_ids=[RUN_ID]),
            ["SIMULATION"],
            ("CHECK_EVIDENCE_MISMATCH", 409, "历史回放必须使用不同原始样本的真实回放运行"),
            id="wrong-replay-kind",
        ),
        pytest.param(
            CheckEvidence(replay_run_ids=[RUN_ID, SECOND_RUN_ID]),
            ["REPLAY", "REPLAY"],
            ("CHECK_EVIDENCE_MISMATCH", 409, "历史回放必须使用不同原始样本的真实回放运行"),
            id="shared-replay-source",
        ),
        pytest.param(
            CheckEvidence(replay_run_ids=[RUN_ID]),
            [],
            ("CHECK_EVIDENCE_MISMATCH", 409, "证据必须属于本租户、策略和确切候选 revision"),
            id="run-missing-or-invisible",
        ),
    ],
)
async def test_evidence_reference_rejection_reaches_model(
    candidate: Change,
    reader: Actor,
    evidence: CheckEvidence,
    run_kinds: list[str],
    expected_error: tuple[str, int, str],
) -> None:
    rows = [
        Run(
            uid=uid,
            kind=kind,
            policy_id=candidate.policy_id,
            candidate_change_id=candidate.id,
            candidate_revision=candidate.revision,
            bundle_digest=candidate.content_digest,
            inputs={"source_run_id": SOURCE_ID},
        )
        for uid, kind in zip((RUN_ID, SECOND_RUN_ID), run_kinds, strict=False)
    ]
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = Mock(spec=ScalarResult)
    session.scalars.return_value.all.return_value = rows
    requirements = CheckRequirements(
        fixed_samples=[
            FixedSample(id="defined", inputs={"business_id": "defined-case"}, expected_result={}),
        ]
    )
    with pytest.raises(InputRejectedError) as rejected:
        await EvidenceChecker(session).inspect(candidate, requirements, evidence, reader)
    assert (
        rejected.value.code,
        rejected.value.status_code,
        rejected.value.message,
    ) == expected_error
    feedback = RecoverableToolErrors.message(
        rejected.value, name="rules_check", tool_call_id="check"
    )
    assert feedback is not None and feedback.status == "error" and feedback.tool_call_id == "check"
    error = json.loads(str(feedback.content))["error"]
    assert error["code"] == rejected.value.code and error["message"] == rejected.value.message
    assert error["recoverable"] is True and error["next_action"]
    assert all(uid not in str(feedback.content) for uid in (RUN_ID, SECOND_RUN_ID, SOURCE_ID))
    session.scalars.assert_awaited_once()


async def test_evidence_permission_denial_stops_before_lookup(
    candidate: Change, reader: Actor
) -> None:
    session = AsyncMock(spec=AsyncSession)
    actor = reader.model_copy(update={"permissions": frozenset()})
    with pytest.raises(DomainError) as denied:
        await EvidenceChecker(session).inspect(
            candidate, CheckRequirements(), CheckEvidence(replay_run_ids=[RUN_ID]), actor
        )
    assert (denied.value.code, denied.value.status_code) == ("FORBIDDEN", 403)
    assert RUN_ID not in denied.value.message
    assert (
        RecoverableToolErrors.message(denied.value, name="rules_check", tool_call_id="check")
        is None
    )
    assert session.mock_calls == []
