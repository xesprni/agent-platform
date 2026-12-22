"""严格离线导出schema：校验固定桶、有限数值与目录标签，不接收任意日志载荷。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from agent_platform.shared.observability.catalog import DEFINITIONS, MetricKind, MetricsLimits
from agent_platform.shared.observability.contracts import MetricName, ProcessRole


class SafeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class MetricSeries(SafeModel):
    """counter.total为累计增量；histogram为不重叠桶；gauge.value仅为最后观测。"""

    name: MetricName
    labels: tuple[str, ...] = Field(max_length=3)
    count: int = Field(ge=1, le=MetricsLimits.MAX_COUNTER)
    total: float = Field(ge=0, le=MetricsLimits.MAX_VALUE)
    buckets: tuple[int, ...] = ()
    minimum: float = Field(ge=0, le=MetricsLimits.MAX_VALUE)
    maximum: float = Field(ge=0, le=MetricsLimits.MAX_VALUE)
    value: float = Field(ge=0, le=MetricsLimits.MAX_VALUE)
    observed_at: AwareDatetime

    @model_validator(mode="after")
    def valid_series(self) -> MetricSeries:
        """拒绝标签污染/直方图伪造，报错不重复不可信原文。"""
        definition = DEFINITIONS[self.name]
        if not definition.accepts(self.labels):
            raise ValueError("指标标签不符合固定目录")
        if self.minimum > self.maximum or not self.minimum <= self.value <= self.maximum:
            raise ValueError("观测范围无效")
        if definition.kind == MetricKind.HISTOGRAM:
            if (
                len(self.buckets) != len(MetricsLimits.DURATION_BOUNDS) + 1
                or any(value < 0 for value in self.buckets)
                or sum(self.buckets) != self.count
            ):
                raise ValueError("直方图桶计数无效")
        elif self.buckets:
            raise ValueError("非直方图不能包含桶")
        return self


class Diagnostics(SafeModel):
    """固定诊断不占动态series配额，不携带原始无效数据。"""

    rejected: int = Field(default=0, ge=0)
    dropped_series: int = Field(default=0, ge=0)
    overflow: int = Field(default=0, ge=0)
    export_failures: int = Field(default=0, ge=0)


class MetricsSnapshot(SafeModel):
    """只能代表指定进程的遥测，不能冒充集群权威事实。"""

    schema_version: Literal[1] = 1
    scope: Literal["process_partial"] = "process_partial"
    instance_id: UUID
    pid: int = Field(gt=0)
    role: ProcessRole
    sequence: int = Field(ge=1)
    started_at: AwareDatetime
    collected_at: AwareDatetime
    enabled: bool
    owner_valid: bool = True
    instrumented: tuple[MetricName, ...]
    duration_bounds: tuple[float, ...] = MetricsLimits.DURATION_BOUNDS
    diagnostics: Diagnostics
    series: tuple[MetricSeries, ...] = Field(max_length=MetricsLimits.MAX_SERIES)

    @model_validator(mode="after")
    def valid_snapshot(self) -> MetricsSnapshot:
        """导入时保留作用域和能力声明；不能由任意桶伪装同一版本。"""
        if self.duration_bounds != MetricsLimits.DURATION_BOUNDS:
            raise ValueError("直方图边界不兼容")
        if self.collected_at < self.started_at or len(set(self.instrumented)) != len(
            self.instrumented
        ):
            raise ValueError("快照范围无效")
        keys = {(entry.name, entry.labels) for entry in self.series}
        if len(keys) != len(self.series) or any(
            entry.name not in self.instrumented for entry in self.series
        ):
            raise ValueError("时序重复或指标未接入")
        if any(
            not self.started_at <= entry.observed_at <= self.collected_at for entry in self.series
        ):
            raise ValueError("时序超出快照时间范围")
        if (not self.enabled or not self.owner_valid) and self.series:
            raise ValueError("不可用进程不能导出观测")
        return self


class SnapshotChunk(SafeModel):
    """每块只携带严格快照JSON片段，摘要防止混合不同快照的分片。"""

    event: Literal["metrics_snapshot_chunk"] = "metrics_snapshot_chunk"
    schema_version: Literal[1] = 1
    instance_id: UUID
    sequence: int = Field(ge=1)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    index: int = Field(ge=0, le=2047)
    chunks: int = Field(ge=1, le=2048)
    complete: bool = True
    payload: str = Field(max_length=65536)

    @model_validator(mode="after")
    def valid_chunk(self) -> SnapshotChunk:
        if self.index >= self.chunks or (not self.complete and self.payload):
            raise ValueError("分片索引或不完整摘要无效")
        return self


class ReportSeries(SafeModel):
    """汇总仅合并同目录计数，gauge仍保留各进程值，不能冒充全局总量。"""

    name: MetricName
    role: ProcessRole
    label_names: tuple[str, ...]
    labels: tuple[str, ...]
    kind: MetricKind
    count: int
    total: float | None
    buckets: tuple[int, ...]
    gauge_value: float | None = None
    gauge_instance: UUID | None = None
    observed_at: datetime | None = None
    stale: bool = False


class MetricCoverage(SafeModel):
    """目录尚未接入与已接入但尚未观察分开，不伪造零历史。"""

    name: MetricName
    status: Literal["UNINSTRUMENTED", "NO_OBSERVATIONS", "OBSERVED", "DISABLED"]


class MetricsReport(SafeModel):
    """只汇总输入覆盖的进程生命周期，不宣称集群全量或窗口内增量。"""

    scope: Literal["observed_processes_partial"] = "observed_processes_partial"
    counter_scope: Literal["process_lifetime_latest"] = "process_lifetime_latest"
    instances: int
    collected_from: AwareDatetime | None
    collected_to: AwareDatetime | None
    lifetime_from: AwareDatetime | None
    incomplete_snapshots: int
    rejected_inputs: int
    diagnostics: Diagnostics
    coverage: tuple[MetricCoverage, ...]
    series: tuple[ReportSeries, ...]
