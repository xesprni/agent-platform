"""有界JSON分片与离线汇总；日志只当数据，不执行内容或导入动态schema。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import ValidationError

from agent_platform.shared.observability.catalog import DEFINITIONS, MetricKind
from agent_platform.shared.observability.contracts import MetricName, MetricsOptions
from agent_platform.shared.observability.schemas import (
    Diagnostics,
    MetricCoverage,
    MetricsReport,
    MetricsSnapshot,
    ReportSeries,
    SnapshotChunk,
)


class ExportLimits:
    """离线输入及内存上限，不随日志输入扩大。"""

    MAX_INPUT_BYTES = 20 * 1024 * 1024
    MAX_LINES = 100000
    MAX_INSTANCES = 32
    MAX_PENDING = 64
    MAX_WINDOW_SECONDS = 86400
    GAUGE_STALE_SECONDS = 90


class SnapshotEncoder:
    """编码不做I/O；超预算只返回显式incomplete标记，不冒充空指标。"""

    def __init__(self, options: MetricsOptions | None = None) -> None:
        self.options = options or MetricsOptions()

    def encode(self, snapshot: MetricsSnapshot) -> tuple[str, ...]:
        """固定schema是ASCII，预留JSON转义最大膨胀预算，单条严格受限。"""
        payload = snapshot.model_dump_json()
        digest = hashlib.sha256(payload.encode()).hexdigest()
        maximum = self.options.max_chunk_bytes
        # 固定目录无非ASCII自由标签，每字符最坏转义6字节，额外512字节包络。
        size = (maximum - 512) // 6
        incomplete = (
            SnapshotChunk(
                instance_id=snapshot.instance_id,
                sequence=snapshot.sequence,
                digest=digest,
                index=0,
                chunks=1,
                complete=False,
                payload="",
            ).model_dump_json(),
        )
        if (
            len(payload.encode()) > self.options.max_snapshot_bytes
            or (len(payload) + size - 1) // size > 2048
        ):
            return incomplete
        fragments = tuple(
            payload[offset : offset + size] for offset in range(0, len(payload), size)
        )
        lines = tuple(
            SnapshotChunk(
                instance_id=snapshot.instance_id,
                sequence=snapshot.sequence,
                digest=digest,
                index=index,
                chunks=len(fragments),
                payload=part,
            ).model_dump_json()
            for index, part in enumerate(fragments)
        )
        if sum(len(line.encode()) + 1 for line in lines) > self.options.max_snapshot_bytes or any(
            len(line.encode()) > maximum for line in lines
        ):
            return incomplete
        return lines


@dataclass
class _Pending:
    digest: str
    chunks: int
    parts: dict[int, str] = field(default_factory=dict)
    size: int = 0


class SnapshotMerger:
    """最多32实例，累积counter取各实例最新快照，gauge逐实例保留。"""

    def __init__(self) -> None:
        self._latest: dict[UUID, MetricsSnapshot] = {}
        self._pending: dict[tuple[UUID, int], _Pending] = {}
        self._instances: set[UUID] = set()
        self._bytes = 0
        self._lines = 0
        self._invalid = 0
        self._incomplete = 0
        self._first: datetime | None = None
        self._last: datetime | None = None

    def consume(self, line: str) -> None:
        """超预算停止报告，格式问题只计拒绝；异常不包含输入正文。"""
        self._bytes += len(line.encode())
        self._lines += 1
        if self._bytes > ExportLimits.MAX_INPUT_BYTES or self._lines > ExportLimits.MAX_LINES:
            raise ValueError("指标输入超过总量上限")
        if len(line.encode()) > 65536:
            raise ValueError("指标输入行超过64KiB")
        try:
            chunk = SnapshotChunk.model_validate_json(line)
        except ValidationError:
            self._invalid += 1
            return
        if chunk.instance_id not in self._instances:
            if len(self._instances) >= ExportLimits.MAX_INSTANCES:
                raise ValueError("指标进程实例数超过上限")
            self._instances.add(chunk.instance_id)
        if not chunk.complete:
            self._incomplete += 1
            return
        latest = self._latest.get(chunk.instance_id)
        if latest and chunk.sequence <= latest.sequence:
            return
        key = chunk.instance_id, chunk.sequence
        pending = self._pending.get(key)
        if pending is None:
            if len(self._pending) >= ExportLimits.MAX_PENDING:
                raise ValueError("未完成指标快照数超过上限")
            pending = _Pending(digest=chunk.digest, chunks=chunk.chunks)
            self._pending[key] = pending
        if pending.digest != chunk.digest or pending.chunks != chunk.chunks:
            self._invalid += 1
            return
        previous = pending.parts.get(chunk.index)
        if previous is not None:
            if previous != chunk.payload:
                self._invalid += 1
            return
        pending.parts[chunk.index] = chunk.payload
        pending.size += len(chunk.payload.encode())
        if pending.size > 1048576:
            raise ValueError("单个指标快照超过1MiB")
        if len(pending.parts) != pending.chunks:
            return
        payload = "".join(pending.parts[index] for index in range(pending.chunks))
        del self._pending[key]
        if hashlib.sha256(payload.encode()).hexdigest() != pending.digest:
            self._invalid += 1
            return
        try:
            snapshot = MetricsSnapshot.model_validate_json(payload)
        except ValidationError:
            self._invalid += 1
            return
        if (snapshot.instance_id, snapshot.sequence) != key or not snapshot.owner_valid:
            self._invalid += 1
            return
        self._accept(snapshot)

    def _accept(self, snapshot: MetricsSnapshot) -> None:
        first = min(self._first or snapshot.collected_at, snapshot.collected_at)
        last = max(self._last or snapshot.collected_at, snapshot.collected_at)
        if (last - first).total_seconds() > ExportLimits.MAX_WINDOW_SECONDS:
            raise ValueError("指标采集窗口超过24小时")
        previous = self._latest.get(snapshot.instance_id)
        if previous and (
            snapshot.started_at != previous.started_at
            or snapshot.pid != previous.pid
            or snapshot.role != previous.role
            or snapshot.instrumented != previous.instrumented
            or snapshot.enabled != previous.enabled
            or snapshot.collected_at < previous.collected_at
        ):
            self._invalid += 1
            return
        if previous:
            new_series = {(item.name, item.labels): item for item in snapshot.series}
            for old in previous.series:
                new = new_series.get((old.name, old.labels))
                if (
                    new is None
                    or new.count < old.count
                    or new.total < old.total
                    or any(
                        current < before
                        for current, before in zip(new.buckets, old.buckets, strict=True)
                    )
                ):
                    self._invalid += 1
                    return
            if any(
                getattr(snapshot.diagnostics, field) < getattr(previous.diagnostics, field)
                for field in ("rejected", "dropped_series", "overflow", "export_failures")
            ):
                self._invalid += 1
                return
        self._first, self._last = first, last
        self._latest[snapshot.instance_id] = snapshot
        # 新完整快照取代同实例更早残片，仍登记残片覆盖不足。
        obsolete = [
            key
            for key in self._pending
            if key[0] == snapshot.instance_id and key[1] <= snapshot.sequence
        ]
        for key in obsolete:
            del self._pending[key]
            self._incomplete += 1

    def report(self, *, now: datetime | None = None) -> MetricsReport:
        """只合并计数/桶，不从桶伪造精确分位；gauge不跨实例求总量。"""
        collected = list(self._latest.values())
        moment = now or datetime.now(UTC)
        grouped: dict[tuple[str, ...], ReportSeries] = {}
        observed: set[MetricName] = set()
        active: set[MetricName] = set()
        declared: set[MetricName] = set()
        for snapshot in collected:
            declared.update(snapshot.instrumented)
            if snapshot.enabled:
                active.update(snapshot.instrumented)
            for item in snapshot.series:
                observed.add(item.name)
                definition = DEFINITIONS[item.name]
                key = (snapshot.role.value, item.name.value, *item.labels)
                if definition.kind == MetricKind.GAUGE:
                    key = (*key, str(snapshot.instance_id))
                previous = grouped.get(key)
                grouped[key] = ReportSeries(
                    name=item.name,
                    role=snapshot.role,
                    label_names=definition.label_names,
                    labels=item.labels,
                    kind=definition.kind,
                    count=item.count + (previous.count if previous else 0),
                    total=None
                    if definition.kind == MetricKind.GAUGE
                    else item.total + (previous.total or 0 if previous else 0),
                    buckets=tuple(
                        left + right
                        for left, right in zip(item.buckets, previous.buckets, strict=True)
                    )
                    if previous
                    else item.buckets,
                    gauge_value=item.value if definition.kind == MetricKind.GAUGE else None,
                    gauge_instance=snapshot.instance_id
                    if definition.kind == MetricKind.GAUGE
                    else None,
                    observed_at=item.observed_at if definition.kind == MetricKind.GAUGE else None,
                    stale=definition.kind == MetricKind.GAUGE
                    and moment - item.observed_at
                    > timedelta(seconds=ExportLimits.GAUGE_STALE_SECONDS),
                )
        coverage = tuple(
            MetricCoverage(
                name=name,
                status=(
                    "OBSERVED"
                    if name in observed
                    else "NO_OBSERVATIONS"
                    if name in active
                    else "DISABLED"
                    if name in declared
                    else "UNINSTRUMENTED"
                ),
            )
            for name in MetricName
        )
        return MetricsReport(
            instances=len(collected),
            collected_from=self._first,
            collected_to=self._last,
            lifetime_from=min((item.started_at for item in collected), default=None),
            incomplete_snapshots=self._incomplete + len(self._pending),
            rejected_inputs=self._invalid,
            diagnostics=Diagnostics(
                rejected=sum(item.diagnostics.rejected for item in collected),
                dropped_series=sum(item.diagnostics.dropped_series for item in collected),
                overflow=sum(item.diagnostics.overflow for item in collected),
                export_failures=sum(item.diagnostics.export_failures for item in collected),
            ),
            coverage=coverage,
            series=tuple(grouped[key] for key in sorted(grouped)),
        )
