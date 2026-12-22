"""固定分桶向量和左闭右开边界，避免跨部署调量时无意重新分组。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.policies.traffic import (
    RolloutDecision,
    StartRolloutCommand,
    UpdateRolloutCommand,
    subject_bucket,
)


def test_subject_bucket_vector_and_threshold():
    bucket = subject_bucket("tenant-a", "b264eb62-682b-40bf-8b0a-b64a80249262", 7, "客户-0001")
    assert bucket == 1925
    decision = RolloutDecision(
        revision_id="first",
        stable_version=6,
        candidate_version=7,
        basis_points=bucket,
        bucket=bucket,
    )
    assert decision.selected_version == 6
    assert decision.model_copy(update={"basis_points": bucket + 1}).selected_version == 7


@pytest.mark.parametrize("value", [0, 10000, -1, 25.5, True, "500"])
def test_start_accepts_only_partial_integer_basis_points(value):
    with pytest.raises(ValidationError):
        StartRolloutCommand(expected_revision=1, basis_points=value, idempotency_key="start")


@pytest.mark.parametrize(
    "operation",
    [
        {"action": "adjust"},
        {"action": "stop", "basis_points": 10},
        {"action": "promote", "basis_points": 9999},
    ],
)
def test_finish_and_adjust_have_distinct_contracts(operation):
    with pytest.raises(ValidationError):
        UpdateRolloutCommand.model_validate(
            {
                **operation,
                "expected_revision_id": "previous",
                "reason": "验证操作边界",
                "idempotency_key": "update",
            }
        )
