"""只读投影时间在ORM输入与JSON响应二次校验之间保持同一UTC语义。"""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from agent_platform.api.policies.schemas import VersionResponse
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class TimestampView(OrmResponse):
    """最小消费模型，覆盖共享类型而不改变实际业务接口。"""

    created_at: UtcDatetime


@pytest.mark.parametrize("value", [
    datetime(2026, 10, 30, 3, 4, 5),
    datetime(2026, 10, 30, 3, 4, 5, tzinfo=UTC),
    datetime(2026, 10, 30, 11, 4, 5, tzinfo=timezone(timedelta(hours=8))),
    "2026-10-30T03:04:05Z", "2026-10-30T11:04:05+08:00",
])
def test_utc_read_projection_accepts_datetime_and_serialized_response(value):
    view = TimestampView.model_validate({"created_at": value})
    assert view.created_at == datetime(2026, 10, 30, 3, 4, 5, tzinfo=UTC)
    assert view.created_at.tzinfo is UTC
    assert TimestampView.model_validate(view.model_dump(mode="json")) == view


@pytest.mark.parametrize("value", ["not-a-date", None, [], {}])
def test_invalid_timestamps_remain_validation_errors_instead_of_attribute_errors(value):
    with pytest.raises(ValidationError):
        TimestampView.model_validate({"created_at": value})


def test_policy_version_response_keeps_bundle_and_timestamp_after_json_projection():
    record = VersionResponse(id="policy:1", policy_id="policy", version=1,
        bundle={"historical": "unchanged"}, content_digest="digest",
        created_at=datetime(2026, 10, 30, 3, 4, 5))
    assert VersionResponse.model_validate(record.model_dump(mode="json")) == record
