"""固定指标目录、有界聚合和离线合并；不将单元测试当作业务接入证据。"""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from pydantic import ValidationError

from agent_platform.shared.observability.catalog import MetricsLimits
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsOptions,
    Observation,
    Outcome,
    ProcessRole,
    RunKind,
    RunLabels,
    SourceKind,
    SourceLabels,
    Workload,
)
from agent_platform.shared.observability.export import SnapshotEncoder, SnapshotMerger
from agent_platform.shared.observability.registry import NullMetrics, ProcessMetrics
from agent_platform.shared.observability.schemas import MetricsSnapshot, SnapshotChunk


def source_labels(outcome=Outcome.SUCCESS):
    return SourceLabels(source_kind=SourceKind.SQL, workload=Workload.ONLINE, outcome=outcome)


def metrics(**kwargs):
    return ProcessMetrics(role=ProcessRole.EMBEDDED, instrumented=frozenset(MetricName), **kwargs)


def observe(registry, value=1, name=MetricName.SOURCE_CALLS, labels=None):
    registry.observe(Observation(name=name, labels=labels or source_labels(), value=value))


def consume(merger, snapshot):
    for line in SnapshotEncoder().encode(snapshot):
        merger.consume(line)


def test_counts_histograms_and_snapshot_copy():
    registry = metrics()
    for value in (0, 0.001, 0.002, 60, 61):
        observe(registry, value, MetricName.SOURCE_SECONDS)
    snapshot = registry.snapshot()
    item = snapshot.series[0]
    assert item.count == 5 and item.total == pytest.approx(121.003)
    assert sum(item.buckets) == 5 and item.buckets[0] == 2 and item.buckets[-1] == 1
    assert item.minimum == 0 and item.maximum == 61
    with pytest.raises(ValidationError):
        item.total = 99
    observe(registry, 2, MetricName.SOURCE_SECONDS)
    assert snapshot.series[0].count == 5
    assert registry.snapshot().sequence == snapshot.sequence + 1


@pytest.mark.parametrize("value", [-1, float("inf"), float("nan"), True, 10**1000, "secret"])
def test_invalid_values_are_bounded_and_not_exported(value):
    registry = metrics()
    observe(registry, value)
    snapshot = registry.snapshot()
    assert snapshot.diagnostics.rejected == 1 and snapshot.series == ()
    assert "secret" not in snapshot.model_dump_json()


def test_only_enum_labels_and_matching_metric_shapes_are_accepted():
    registry = metrics()
    observe(
        registry,
        labels=SourceLabels(source_kind="doris", workload=Workload.ONLINE, outcome=Outcome.SUCCESS),
    )
    observe(registry, labels=RunLabels(run_kind=RunKind.AGENT, outcome=Outcome.ERROR))
    observe(registry, name="secret-run-id")
    assert registry.snapshot().diagnostics.rejected == 3
    assert registry.snapshot().series == ()


def test_series_bound_preserves_existing_series_and_diagnostics():
    registry = metrics(options=MetricsOptions(max_series=1))
    observe(registry)
    observe(registry, labels=source_labels(Outcome.ERROR))
    observe(registry, 2)
    snapshot = registry.snapshot()
    assert len(snapshot.series) == 1 and snapshot.series[0].total == 3
    assert snapshot.diagnostics.dropped_series == 1


def test_disabled_uninstrumented_and_forked_are_not_observed(monkeypatch):
    registry = metrics(options=MetricsOptions(enabled=False))
    observe(registry)
    assert not registry.snapshot().enabled and registry.snapshot().series == ()
    empty = ProcessMetrics(role=ProcessRole.WORKER, instrumented=frozenset())
    observe(empty)
    assert empty.snapshot().diagnostics.rejected == 1
    forked = metrics()
    observe(forked)
    monkeypatch.setattr("agent_platform.shared.observability.registry.os.getpid", lambda: 999999999)
    observe(forked)
    assert not forked.snapshot().owner_valid and forked.snapshot().series == ()
    NullMetrics().observe(Observation(name=MetricName.SOURCE_CALLS, labels=source_labels()))


def test_threaded_observations_count_exactly():
    registry = metrics()

    def batch():
        for _ in range(100):
            observe(registry)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: batch(), range(4)))
    assert registry.snapshot().series[0].total == 400


def test_overflow_does_not_break_existing_series():
    registry = metrics()
    observe(registry, MetricsLimits.MAX_VALUE)
    observe(registry)
    snapshot = registry.snapshot()
    assert snapshot.series[0].count == 1 and snapshot.diagnostics.overflow == 1


def test_duplicate_out_of_order_chunks_and_process_restart():
    registry = metrics()
    observe(registry)
    first = registry.snapshot()
    observe(registry, 2)
    second = registry.snapshot()
    merger = SnapshotMerger()
    small = SnapshotEncoder(MetricsOptions(max_chunk_bytes=1024))
    lines = small.encode(second)
    assert len(lines) > 1 and all(len(line.encode()) <= 1024 for line in lines)
    for line in reversed(lines):
        merger.consume(line)
        merger.consume(line)
    consume(merger, first)
    restarted = metrics()
    observe(restarted, 4)
    consume(merger, restarted.snapshot())
    report = merger.report()
    assert report.instances == 2 and report.series[0].total == 7
    assert report.series[0].count == 3
    assert report.incomplete_snapshots == 0


def test_incomplete_and_invalid_exports_never_become_zero_success():
    registry = metrics()
    observe(registry)
    snapshot = registry.snapshot()
    lines = SnapshotEncoder(MetricsOptions(max_chunk_bytes=1024, max_snapshot_bytes=1024)).encode(
        snapshot
    )
    assert len(lines) == 1 and not SnapshotChunk.model_validate_json(lines[0]).complete
    merger = SnapshotMerger()
    merger.consume(lines[0])
    merger.consume('{"password":"secret"}')
    report = merger.report()
    assert (
        report.instances == 0 and report.incomplete_snapshots == 1 and report.rejected_inputs == 1
    )
    assert all(item.status == "UNINSTRUMENTED" for item in report.coverage)
    assert "secret" not in report.model_dump_json()


def test_missing_chunks_and_tampered_payload_are_flagged():
    registry = metrics()
    observe(registry)
    snapshot = registry.snapshot()
    lines = SnapshotEncoder(MetricsOptions(max_chunk_bytes=1024)).encode(snapshot)
    merger = SnapshotMerger()
    merger.consume(lines[0])
    assert merger.report().incomplete_snapshots == 1
    another = SnapshotMerger()
    payload = json.loads(SnapshotEncoder().encode(snapshot)[0])
    payload["payload"] += " "
    another.consume(json.dumps(payload))
    assert another.report().rejected_inputs == 1


def test_same_instance_counter_reset_is_rejected():
    registry = metrics()
    observe(registry)
    earlier = registry.snapshot()
    observe(registry, 3)
    later = registry.snapshot()
    merger = SnapshotMerger()
    consume(merger, later)
    forged = earlier.model_copy(
        update={"sequence": later.sequence + 1, "collected_at": later.collected_at}
    )
    consume(merger, forged)
    report = merger.report()
    assert report.rejected_inputs == 1 and report.series[0].total == 4


def test_gauge_is_not_summed_and_staleness_is_visible():
    merger = SnapshotMerger()
    last = None
    for value in (4, 8):
        registry = metrics()
        observe(
            registry,
            value,
            MetricName.READY_UNCLAIMED_SAMPLE,
            RunLabels(run_kind=RunKind.RULE, outcome=Outcome.UNKNOWN),
        )
        last = registry.snapshot()
        consume(merger, last)
    report = merger.report(now=last.collected_at + timedelta(seconds=100))
    assert len(report.series) == 2
    assert {item.gauge_value for item in report.series} == {4, 8}
    assert all(item.stale and item.total is None for item in report.series)


def test_offline_schema_rejects_label_injection_and_incompatible_buckets():
    registry = metrics()
    observe(registry)
    raw = registry.snapshot().model_dump(mode="json")
    raw["series"][0]["labels"][0] = "tenant-secret"
    with pytest.raises(ValidationError):
        MetricsSnapshot.model_validate(raw)
    raw = registry.snapshot().model_dump(mode="json")
    raw["duration_bounds"] = [1]
    with pytest.raises(ValidationError):
        MetricsSnapshot.model_validate(raw)


def test_report_cli_exports_bounded_json_and_rejects_overwrite(tmp_path):
    registry = metrics()
    observe(registry)
    source = tmp_path / "metrics.jsonl"
    source.write_text("\n".join(SnapshotEncoder().encode(registry.snapshot())) + "\n")
    output = tmp_path / "report"
    args = [sys.executable, "tools/observability_report.py", str(source), str(output)]
    process = subprocess.run(args, capture_output=True, timeout=10)
    assert process.returncode == 0
    result = json.loads((output / "report.json").read_text())
    assert result["report"]["instances"] == 1
    assert result["report"]["series"][0]["total"] == 1
    assert "不是集群总量" in (output / "report.md").read_text()
    assert subprocess.run(args, capture_output=True, timeout=10).returncode == 2


def test_offline_instance_and_window_limits():
    merger = SnapshotMerger()
    for _ in range(32):
        consume(merger, metrics().snapshot())
    with pytest.raises(ValueError, match="实例数"):
        consume(merger, metrics().snapshot())
    merger = SnapshotMerger()
    registry = metrics()
    first = registry.snapshot()
    consume(merger, first)
    future = first.model_copy(
        update={"sequence": 2, "collected_at": first.collected_at + timedelta(days=2)}
    )
    with pytest.raises(ValueError, match="24小时"):
        consume(merger, future)
