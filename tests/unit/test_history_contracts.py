"""历史输入边界：时区、窗口、分页和可信身份不能由模型扩大。"""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agent_platform.modules.history.contracts import HistoryListQuery, HistoryWindow


def test_history_window_normalizes_timezone_and_accepts_exact_limit() -> None:
    window = HistoryWindow(start="2026-01-01T08:00:00+08:00", end="2026-02-01T00:00:00Z")
    assert window.start == datetime(2026, 1, 1, tzinfo=UTC)
    assert window.end - window.start == timedelta(days=31)


@pytest.mark.parametrize(
    "start,end",
    [
        ("2026-01-01T00:00:00", "2026-01-02T00:00:00Z"),
        ("2026-01-01T00:00:00Z", "2026-01-02T00:00:00"),
        ("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        ("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z"),
        ("2026-01-01T00:00:00Z", "2026-02-01T00:00:00.000001Z"),
    ],
)
def test_history_rejects_ambiguous_or_unbounded_windows(start: str, end: str) -> None:
    with pytest.raises(ValidationError):
        HistoryWindow(start=start, end=end)


@pytest.mark.parametrize(
    "extra",
    [
        {"tenant_id": "other"},
        {"permissions": ["data.read"]},
        {"as_of_time": "now"},
        {"kind": "AGENT"},
        {"kind": "REPLAY"},
        {"limit": 101},
        {"limit": 0},
        {"cursor": "x" * 1025},
    ],
)
def test_query_rejects_identity_override_and_unbounded_pagination(extra: dict) -> None:
    with pytest.raises(ValidationError):
        HistoryListQuery.model_validate(
            {
                "policy_id": "policy",
                "window": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"},
                **extra,
            }
        )


@pytest.mark.parametrize(
    "target",
    [
        {"candidate_change_id": "draft"},
        {"candidate_change_id": "draft", "expected_candidate_revision": 1},
        {"expected_candidate_revision": 1, "expected_candidate_digest": "a" * 64},
        {
            "candidate_change_id": "draft",
            "expected_candidate_revision": 1,
            "expected_candidate_digest": "wrong",
        },
    ],
)
def test_replay_requires_exact_complete_candidate_identity(target: dict) -> None:
    from agent_platform.modules.history.contracts import HistoryReplayQuery

    with pytest.raises(ValidationError):
        HistoryReplayQuery.model_validate(
            {
                "policy_id": "policy",
                "run_id": "source",
                "window": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"},
                **target,
            }
        )
