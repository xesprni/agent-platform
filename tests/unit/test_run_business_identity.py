"""策略执行业务编号边界：不做隐式转换、不与主体或幂等编号混用。"""

from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_platform.modules.runs.business_identity import (
    BusinessId,
    BusinessIdLimits,
    require_business_id,
    resolve_business_id,
)
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize(
    "value", [None, 7, True, "", " ", " order", "order ", "a\nb", "a\x00b", "a\u200bb", "x" * 161]
)
def test_business_id_rejects_missing_coercion_and_invisible_characters(value: object) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(BusinessId).validate_python(value)


@pytest.mark.parametrize(
    "value", ["00017", "Order-A", "order-a", "订单-0001", "x" * BusinessIdLimits.MAX_LENGTH]
)
def test_business_id_preserves_original_business_meaning(value: str) -> None:
    assert TypeAdapter(BusinessId).validate_python(value) == value


def test_evaluation_cannot_substitute_subject_or_request_for_business_id() -> None:
    with pytest.raises(ValidationError) as failure:
        EvaluationCommand.model_validate(
            {
                "request_id": "request-1",
                "subject_id": "person-1",
                "scenario": "order",
                "event_time": datetime(2026, 10, 27, tzinfo=UTC),
                "data": {"business_id": "nested"},
            }
        )
    assert any(error["loc"] == ("business_id",) for error in failure.value.errors())


def test_reprocessing_inherits_known_id_but_does_not_guess_missing_id() -> None:
    assert resolve_business_id(source_business_id="0007", supplied_business_id=None) == "0007"
    assert (
        resolve_business_id(source_business_id=None, supplied_business_id="old-order")
        == "old-order"
    )
    with pytest.raises(DomainError) as missing:
        require_business_id(None)
    assert missing.value.code == "BUSINESS_ID_REQUIRED"
    with pytest.raises(DomainError) as mismatch:
        resolve_business_id(source_business_id="Order-1", supplied_business_id="order-1")
    assert mismatch.value.code == "BUSINESS_ID_MISMATCH"
