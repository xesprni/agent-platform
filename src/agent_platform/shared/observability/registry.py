"""构造注入的进程内指标，固定内存上限；无数据库、网络或后台任务。"""

import bisect
import math
import os
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import uuid4

from agent_platform.shared.observability.catalog import DEFINITIONS, MetricKind, MetricsLimits
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsOptions,
    Observation,
    ProcessRole,
)
from agent_platform.shared.observability.schemas import Diagnostics, MetricSeries, MetricsSnapshot


class NullMetrics:
    """未接入或显式关闭时不分配时序，不把缺测解释为零事件。"""

    def observe(self, observation: Observation) -> None:
        """兼容同一窄接口，既不记录也不输出输入。"""


@dataclass
class _Series:
    count: int = 0
    total: float = 0
    buckets: list[int] = field(default_factory=list)
    minimum: float = math.inf
    maximum: float = 0
    value: float = 0
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class ProcessMetrics:
    """线程安全的有限累计器；fork后旧实例失效，输出显式不可用状态。"""

    def __init__(
        self,
        *,
        role: ProcessRole,
        instrumented: frozenset[MetricName],
        options: MetricsOptions | None = None,
    ) -> None:
        self.options = options or MetricsOptions()
        self.role = role
        if type(role) is not ProcessRole or any(
            type(name) is not MetricName for name in instrumented
        ):
            raise ValueError("指标角色和接入目录必须为固定枚举")
        self.instrumented = tuple(sorted(instrumented))
        self._pid = os.getpid()
        self._instance_id = uuid4()
        self._started_at = datetime.now(UTC)
        self._sequence = 0
        self._lock = threading.Lock()
        self._series: dict[tuple[MetricName, tuple[str, ...]], _Series] = {}
        self._rejected = 0
        self._dropped = 0
        self._overflow = 0
        self._export_failures = 0

    def observe(self, observation: Observation) -> None:
        """只接收固定目录标量；数值和label错误不输出原文，不影响业务异常。"""
        # fork可能继承锁的持有态，必须在锁外拒绝父进程实例。
        if os.getpid() != self._pid or not self.options.enabled:
            return
        with self._lock:
            if type(observation) is not Observation or type(observation.name) is not MetricName:
                self._rejected = min(self._rejected + 1, MetricsLimits.MAX_COUNTER)
                return
            definition = DEFINITIONS.get(observation.name)
            labels = definition.values(observation.labels) if definition else None
            value = observation.value
            if (
                definition is None
                or observation.name not in self.instrumented
                or labels is None
                or type(value) not in {int, float}
                or not 0 <= value <= MetricsLimits.MAX_VALUE
                or not math.isfinite(value)
            ):
                self._rejected = min(self._rejected + 1, MetricsLimits.MAX_COUNTER)
                return
            key = observation.name, labels
            series = self._series.get(key)
            if series is None:
                if len(self._series) >= self.options.max_series:
                    self._dropped = min(self._dropped + 1, MetricsLimits.MAX_COUNTER)
                    return
                series = _Series(
                    buckets=[0] * (len(MetricsLimits.DURATION_BOUNDS) + 1)
                    if definition.kind == MetricKind.HISTOGRAM
                    else []
                )
                self._series[key] = series
            if (
                series.count >= MetricsLimits.MAX_COUNTER
                or series.total + value > MetricsLimits.MAX_VALUE
            ):
                self._overflow = min(self._overflow + 1, MetricsLimits.MAX_COUNTER)
                return
            series.count += 1
            series.total += value
            series.minimum = min(series.minimum, value)
            series.maximum = max(series.maximum, value)
            series.value = value
            series.observed_at = datetime.now(UTC)
            if series.buckets:
                series.buckets[bisect.bisect_left(MetricsLimits.DURATION_BOUNDS, value)] += 1

    def record_export_failure(self) -> None:
        """导出器恢复后可报告此前输出故障；计数饱和，不保存失败正文。"""
        if os.getpid() == self._pid:
            with self._lock:
                self._export_failures = min(self._export_failures + 1, MetricsLimits.MAX_COUNTER)

    def snapshot(self) -> MetricsSnapshot:
        """导出日志快照，每次分配一个新的分片序号。"""
        return self._read_snapshot(advance_sequence=True)

    def scrape_snapshot(self) -> MetricsSnapshot:
        """读取当前累计值，不清空时序，也不占用周期日志的下一个序号。"""
        return self._read_snapshot(advance_sequence=False)

    def _read_snapshot(self, *, advance_sequence: bool) -> MetricsSnapshot:
        owner_valid = os.getpid() == self._pid
        # fork 后不能获取父进程的锁；旧实例仅报告不可用，不暴露继承的时序。
        if owner_valid:
            with self._lock:
                sequence = self._sequence + 1
                if advance_sequence:
                    self._sequence = sequence
                collected_at = datetime.now(UTC)
                diagnostics = self._diagnostics()
                # 锁内只复制同一时点的标量与桶，排序、校验和编码不阻塞业务记录。
                samples = [
                    (key, replace(item, buckets=item.buckets.copy()))
                    for key, item in self._series.items()
                    if item.count
                ]
        else:
            sequence = self._sequence + 1
            collected_at = datetime.now(UTC)
            diagnostics = self._diagnostics()
            samples = []
        series = tuple(
            MetricSeries(
                name=name,
                labels=labels,
                count=item.count,
                total=item.total,
                buckets=tuple(item.buckets),
                minimum=item.minimum,
                maximum=item.maximum,
                value=item.value,
                observed_at=item.observed_at,
            )
            for (name, labels), item in sorted(samples)
        )
        return MetricsSnapshot(
            instance_id=self._instance_id,
            pid=self._pid,
            role=self.role,
            sequence=sequence,
            started_at=self._started_at,
            collected_at=collected_at,
            enabled=self.options.enabled,
            owner_valid=owner_valid,
            instrumented=self.instrumented,
            diagnostics=diagnostics,
            series=series,
        )

    def _diagnostics(self) -> Diagnostics:
        return Diagnostics(
            rejected=self._rejected,
            dropped_series=self._dropped,
            overflow=self._overflow,
            export_failures=self._export_failures,
        )
