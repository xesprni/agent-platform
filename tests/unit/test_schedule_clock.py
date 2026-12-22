"""逻辑窗口、标准五段 cron 与夏令时边界使用同一时钟算法。"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agent_platform.modules.schedules.clock import ScheduleClock
from agent_platform.modules.schedules.schemas import TimetableSpec
from agent_platform.shared.contracts import DomainError


def test_interval_misfire_uses_latest_logical_time() -> None:
    spec = TimetableSpec(schedule_type="interval", interval_seconds=60)
    first = datetime(2026, 1, 1, tzinfo=UTC)
    result = ScheduleClock().due(spec, first, datetime(2026, 1, 1, 0, 5, 22, tzinfo=UTC))
    assert result.scheduled_for == datetime(2026, 1, 1, 0, 5, tzinfo=UTC)
    assert result.next_run_at == datetime(2026, 1, 1, 0, 6, tzinfo=UTC)
    assert result.skipped_count == 5
    assert result.skipped_to == datetime(2026, 1, 1, 0, 4, tzinfo=UTC)


def test_spring_nonexistent_time_is_skipped() -> None:
    spec = TimetableSpec(
        schedule_type="cron", cron_expression="30 2 * * *", timezone="America/New_York"
    )
    assert ScheduleClock().next(spec, datetime(2026, 3, 8, 0, tzinfo=UTC)) == datetime(
        2026, 3, 9, 6, 30, tzinfo=UTC
    )


def test_fall_ambiguous_time_runs_once_and_latest_due_is_correct() -> None:
    spec = TimetableSpec(
        schedule_type="cron", cron_expression="30 1 * * *", timezone="America/New_York"
    )
    clock = ScheduleClock()
    first = clock.next(spec, datetime(2026, 11, 1, 0, tzinfo=UTC))
    assert first == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert clock.next(spec, first) == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)
    due = clock.due(
        spec, datetime(2026, 10, 31, 5, 30, tzinfo=UTC), datetime(2026, 11, 1, 6, 15, tzinfo=UTC)
    )
    assert due.scheduled_for == first


def test_cron_misfire_and_hong_kong_preview() -> None:
    spec = TimetableSpec(
        schedule_type="cron", cron_expression="0 9 * * *", timezone="Asia/Hong_Kong"
    )
    clock = ScheduleClock()
    assert clock.preview(spec, datetime(2026, 10, 23, 0, tzinfo=UTC), 1) == [
        "2026-10-23T01:00:00+00:00"
    ]
    result = clock.due(
        spec, datetime(2026, 10, 20, 1, tzinfo=UTC), datetime(2026, 10, 23, 3, tzinfo=UTC)
    )
    assert result.skipped_count == 3


@pytest.mark.parametrize("cron", ["* * * * * *", "bad", "99 99 * * *"])
def test_invalid_cron_is_rejected(cron: str) -> None:
    with pytest.raises(ValidationError):
        TimetableSpec(schedule_type="cron", cron_expression=cron)


def test_impossible_cron_date_returns_validation_error_but_leap_day_is_valid() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = ScheduleClock()
    with pytest.raises(DomainError) as rejected:
        clock.preview(TimetableSpec(schedule_type="cron", cron_expression="0 0 31 2 *"), start)
    assert (rejected.value.code, rejected.value.status_code) == ("CRON_SEARCH_EXHAUSTED", 422)
    assert clock.next(TimetableSpec(schedule_type="cron", cron_expression="0 0 29 2 *"), start) == (
        datetime(2028, 2, 29, tzinfo=UTC)
    )


def test_scan_requires_source_completeness_and_rejects_stale_watermark() -> None:
    from agent_platform.modules.schedules.scan import DataScanRunner
    from agent_platform.modules.schedules.schemas import ScanSpec

    data = {
        "connection_id": "source",
        "connection_revision": 1,
        "operation": {"connection_ref": "source", "path": "/events"},
        "initial_cursor": {"event_time": "2026-01-01T00:00:00Z"},
    }
    with pytest.raises(ValidationError):
        ScanSpec.model_validate(data)
    data["operation"]["quality"] = {"watermark_path": "complete_through"}
    spec = ScanSpec.model_validate(data)
    with pytest.raises(DomainError) as caught:
        DataScanRunner._validate_watermark(
            {"complete_through": "2026-01-01T00:00:00Z"}, spec, datetime(2026, 1, 2, tzinfo=UTC)
        )
    assert caught.value.code == "SCAN_WATERMARK_STALE"
    DataScanRunner._validate_watermark(
        {"complete_through": "2026-01-02T00:00:00Z"}, spec, datetime(2026, 1, 2, tzinfo=UTC)
    )
