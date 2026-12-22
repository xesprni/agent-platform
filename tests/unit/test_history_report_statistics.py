"""手算报告边界，纯统计测试不替代 ORM 授权、固定事实投影与工具验收。"""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agent_platform.modules.history.contracts import HistoryWindow
from agent_platform.modules.history.report_contracts import (
    ReportLabels,
    ReportLimits,
    ReportNodeFact,
    ReportPair,
    ReportQuery,
    ReportRunFact,
    ReportVersion,
)
from agent_platform.modules.history.report_statistics import ReportStatisticsService
from agent_platform.modules.runs.models import RunStatus
from agent_platform.shared.contracts import DomainError, InputRejectedError

START = datetime(2026, 10, 1, tzinfo=UTC)
BASELINE = ReportVersion(policy_version=1, bundle_digest="a" * 64)
CANDIDATE = ReportVersion(
    candidate_change_id="candidate", candidate_revision=2, bundle_digest="b" * 64
)


def pair(index: int) -> ReportPair:
    """默认成功样本，源耗时2秒，复核1秒，只有结果中辅助序号变化。"""
    source = ReportRunFact(
        run_id=f"source-{index}",
        policy_id="policy",
        kind="RULE",
        status=RunStatus.SUCCEEDED,
        version=BASELINE,
        created_at=START + timedelta(hours=index),
        completed_at=START + timedelta(hours=index, seconds=2),
        result={"decision": "PASS", "metadata": index},
        result_available=True,
        nodes=(ReportNodeFact(node_id="data", kind="data", status="OK"),),
        snapshot_keys=(f"operation:{index}",),
    )
    replay = ReportRunFact(
        run_id=f"replay-{index}",
        policy_id="policy",
        kind="REPLAY",
        status=RunStatus.SUCCEEDED,
        version=CANDIDATE,
        created_at=START + timedelta(days=20),
        completed_at=START + timedelta(days=20, seconds=1),
        result={"decision": "PASS", "metadata": index + 1},
        result_available=True,
        nodes=(ReportNodeFact(node_id="data", kind="data", status="MISSING"),),
    )
    return ReportPair(source=source, replay=replay, source_run_id=source.run_id)


def query(pairs: tuple[ReportPair, ...], *, decision: bool = True) -> ReportQuery:
    return ReportQuery(
        policy_id="policy",
        window=HistoryWindow(start=START, end=START + timedelta(days=1)),
        replay_run_ids=[item.replay.run_id for item in pairs],
        decision_path=["decision"] if decision else None,
    )


def test_hand_counted_partial_results_quality_and_time() -> None:
    first, second, third = pair(1), pair(2), pair(3)
    first = first.model_copy(
        update={
            "replay": first.replay.model_copy(
                update={
                    "nodes": (
                        ReportNodeFact(
                            node_id="data",
                            kind="data",
                            status="MISSING",
                            fields=("MISSING", "OK"),
                            field_contract_known=True,
                        ),
                        ReportNodeFact(
                            node_id="feature",
                            kind="feature",
                            fields=("UNKNOWN",),
                            field_contract_known=True,
                        ),
                    ),
                    "trace_truncated": True,
                }
            )
        }
    )
    second = second.model_copy(
        update={
            "replay": second.replay.model_copy(
                update={
                    "status": RunStatus.TIMED_OUT,
                    "result": None,
                    "result_available": False,
                    "completed_at": None,
                    "nodes": None,
                }
            )
        }
    )
    third = third.model_copy(
        update={
            "replay": third.replay.model_copy(
                update={
                    "result": {"other": "no decision"},
                    "nodes": (),
                }
            )
        }
    )
    pairs = (first, second, third)
    result = ReportStatisticsService().calculate(query(pairs), pairs)
    assert result.sample_count == 3
    assert result.result_change.model_dump() == {"numerator": 2, "denominator": 2, "ratio": 1.0}
    assert result.result_unknown == 1
    assert result.decision_change is not None
    assert result.decision_change.model_dump() == {"numerator": 0, "denominator": 1, "ratio": 0.0}
    assert result.decision_unknown == 2
    assert result.replay.failure_rate.numerator == 1
    assert result.replay.failure_rate.denominator == 3
    assert result.replay.quality.nodes["UNKNOWN"].ratio == 0.5
    assert result.replay.quality.nodes["MISSING"].ratio == 0.5
    assert result.replay.quality.fields["OK"].denominator == 3
    assert result.replay.quality.fields["UNKNOWN"].numerator == 1
    assert result.replay.quality.graph_unknown_runs == 1
    assert result.replay.quality.truncated_trace_runs == 1
    assert result.baseline.quality.field_contract_unknown_nodes == 3
    assert result.baseline.quality.fields["OK"].ratio is None
    by_status = {item.status: item for item in result.replay.timing}
    assert by_status[RunStatus.SUCCEEDED].mean_ms == 1000
    assert by_status[RunStatus.SUCCEEDED].available == 2
    assert by_status[RunStatus.TIMED_OUT].samples == 1
    assert by_status[RunStatus.TIMED_OUT].available == 0
    assert by_status[RunStatus.TIMED_OUT].mean_ms is None
    assert result.baseline.timing[0].total_ms == 6000
    assert result.evidence[2].excluded_reason == "DECISION_PATH_MISSING"
    assert result.labels.model_dump() == {
        "status": "NOT_AVAILABLE",
        "accuracy": None,
        "benefit": None,
    }
    assert '"metadata"' not in result.model_dump_json()
    assert result.evidence[0].source_snapshot_keys == ("operation:1",)


def test_all_failed_without_decision_path_has_no_fabricated_rates() -> None:
    item = pair(1)
    item = item.model_copy(
        update={
            "source": item.source.model_copy(
                update={
                    "status": RunStatus.FAILED,
                    "result": None,
                    "result_available": False,
                    "nodes": None,
                }
            )
        }
    )
    result = ReportStatisticsService().calculate(query((item,), decision=False), (item,))
    assert result.result_change.denominator == 0 and result.result_change.ratio is None
    assert result.result_unknown == 1
    assert result.decision_change is None and result.decision_unknown is None
    assert result.baseline.failure_rate.ratio == 1
    assert result.baseline.quality.nodes["MISSING"].ratio is None
    assert result.baseline.timing[0].status == RunStatus.FAILED


def test_mixed_original_versions_and_candidate_source_are_preserved() -> None:
    first, second = pair(1), pair(2)
    second = second.model_copy(
        update={
            "source": second.source.model_copy(
                update={
                    "version": ReportVersion(
                        candidate_change_id="source-candidate",
                        candidate_revision=7,
                        bundle_digest="c" * 64,
                    ),
                }
            )
        }
    )
    pairs = tuple(
        item.model_copy(
            update={
                "replay": item.replay.model_copy(
                    update={
                        "version": ReportVersion(
                            policy_version=item.source.version.policy_version,
                            bundle_digest=item.source.version.bundle_digest,
                        ),
                    }
                )
            }
        )
        for item in (first, second)
    )
    result = ReportStatisticsService().calculate(query(pairs), pairs)
    assert result.comparison_mode == "ORIGINAL_RECHECK"
    assert result.candidate is None
    assert len(result.baselines) == 2
    assert result.baselines[1].candidate_revision == 7


@pytest.mark.parametrize(
    "before,after,expected",
    [
        ({"decision": None}, {"decision": None}, False),
        ({"decision": True}, {"decision": 1}, True),
        ({"decision": {"a": 1, "b": 2}}, {"decision": {"b": 2, "a": 1}}, False),
        ({"decision": None}, {}, None),
    ],
)
def test_decision_null_missing_types_and_order(before, after, expected) -> None:
    item = pair(1)
    item = item.model_copy(
        update={
            "source": item.source.model_copy(update={"result": before}),
            "replay": item.replay.model_copy(update={"result": after}),
        }
    )
    result = ReportStatisticsService().calculate(query((item,)), (item,))
    assert result.evidence[0].decision_changed is expected


@pytest.mark.parametrize(
    "mutation,code",
    [
        ({"policy_id": "other"}, "HISTORY_REPORT_SCOPE_INVALID"),
        ({"created_at": START + timedelta(days=1)}, "HISTORY_REPORT_SCOPE_INVALID"),
        ({"created_at": START - timedelta(microseconds=1)}, "HISTORY_REPORT_SCOPE_INVALID"),
        ({"status": RunStatus.RUNNING}, "HISTORY_REPORT_NOT_TERMINAL"),
        ({"result": None}, "HISTORY_REPORT_INVALID"),
    ],
)
def test_invalid_source_facts_are_rejected(mutation, code) -> None:
    item = pair(1)
    item = item.model_copy(update={"source": item.source.model_copy(update=mutation)})
    with pytest.raises(DomainError) as error:
        ReportStatisticsService().calculate(query((item,)), (item,))
    assert error.value.code == code
    assert isinstance(error.value, InputRejectedError) is (code == "HISTORY_REPORT_NOT_TERMINAL")


def test_duplicate_source_and_mixed_candidate_rejected() -> None:
    first, second = pair(1), pair(2)
    duplicate = second.model_copy(
        update={"source": first.source, "source_run_id": first.source.run_id}
    )
    with pytest.raises(InputRejectedError, match="同一源样本"):
        ReportStatisticsService().calculate(query((first, duplicate)), (first, duplicate))
    changed = second.model_copy(
        update={
            "replay": second.replay.model_copy(
                update={
                    "version": CANDIDATE.model_copy(update={"candidate_revision": 3}),
                }
            )
        }
    )
    with pytest.raises(InputRejectedError, match="不同固定候选"):
        ReportStatisticsService().calculate(query((first, changed)), (first, changed))


def test_input_contract_disallows_empty_duplicate_paths_and_labels() -> None:
    valid = query((pair(1),)).model_dump()
    for update in (
        {"replay_run_ids": []},
        {"replay_run_ids": ["a", "a"]},
        {"decision_path": ["$.x"]},
        {"decision_path": []},
        {"labels": [True]},
        {"tenant_id": "other"},
    ):
        with pytest.raises(ValidationError):
            ReportQuery.model_validate(valid | update)
    with pytest.raises(ValidationError):
        ReportLabels(accuracy=0.9)
    with pytest.raises(DomainError):
        ReportStatisticsService().calculate(query((pair(1),)), ())


def test_large_result_and_report_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    item = pair(1)
    oversized = item.model_copy(
        update={
            "source": item.source.model_copy(
                update={
                    "result": {"large": "x" * ReportLimits.MAX_RESULT_BYTES},
                }
            )
        }
    )
    with pytest.raises(DomainError, match="单样本结果"):
        ReportStatisticsService().calculate(query((oversized,)), (oversized,))
    monkeypatch.setattr(ReportLimits, "MAX_REPORT_BYTES", 100)
    with pytest.raises(InputRejectedError, match="报告证据"):
        ReportStatisticsService().calculate(query((item,)), (item,))


def test_same_candidate_mismatch_code_distinguishes_selection_and_corruption() -> None:
    """混选已有合法回放可反馈；已固定原版回放与源摘要不符必须停止。"""
    first, second = pair(1), pair(2)
    original = first.model_copy(update={
        "replay": first.replay.model_copy(update={"version": BASELINE}),
    })
    mixed = (original, second)
    with pytest.raises(InputRejectedError) as selection:
        ReportStatisticsService().calculate(query(mixed), mixed)
    corrupted = original.model_copy(update={
        "replay": original.replay.model_copy(update={
            "version": BASELINE.model_copy(update={"bundle_digest": "c" * 64}),
        }),
    })
    with pytest.raises(DomainError) as corruption:
        ReportStatisticsService().calculate(query((corrupted,)), (corrupted,))
    assert selection.value.code == corruption.value.code == "HISTORY_REPORT_CANDIDATE_MISMATCH"
    assert not isinstance(corruption.value, InputRejectedError)


def test_unavailable_result_and_invalid_clock_remain_unknown() -> None:
    item = pair(1)
    item = item.model_copy(
        update={
            "source": item.source.model_copy(
                update={
                    "result": None,
                    "result_available": False,
                    "completed_at": START,
                }
            )
        }
    )
    result = ReportStatisticsService().calculate(query((item,)), (item,))
    assert result.evidence[0].excluded_reason == "RESULT_UNAVAILABLE"
    assert result.evidence[0].source_elapsed_ms is None
    assert result.baseline.timing[0].available == 0


def test_report_numbers_have_declared_precision_for_mysql_json_round_trip():
    pairs = tuple(pair(index) for index in (1, 2, 3))
    normalized = tuple(
        item.model_copy(
            update={
                "source": item.source.model_copy(
                    update={"completed_at": item.source.created_at + timedelta(microseconds=13135)}
                ),
                "replay": item.replay.model_copy(
                    update={"result": item.replay.result if index == 0 else item.source.result}
                ),
            }
        )
        for index, item in enumerate(pairs)
    )
    result = ReportStatisticsService().calculate(query(normalized), normalized)
    assert result.result_change.numerator == 1 and result.result_change.denominator == 3
    assert result.result_change.ratio == 0.333333333333
    assert result.baseline.timing[0].total_ms == 39.405
    assert result.baseline.timing[0].mean_ms == 13.135
    assert all(item.source_elapsed_ms == 13.135 for item in result.evidence)
