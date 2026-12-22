"""将一次进程快照转换为 Prometheus 文本；抓取不写入注册表，不附带进程标识。"""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from itertools import accumulate
from typing import Final

from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
    Metric,
)
from prometheus_client.registry import Collector
from prometheus_client.utils import floatToGoString

from agent_platform.shared.observability.catalog import DEFINITIONS, MetricKind
from agent_platform.shared.observability.contracts import MetricName
from agent_platform.shared.observability.schemas import MetricSeries, MetricsSnapshot


class _SnapshotCollector(Collector):
    """转换已有的有界时序；标签名来自指标目录，不引入实例或业务 ID。"""

    PREFIX: Final = "agent_platform_"

    def __init__(self, snapshot: MetricsSnapshot) -> None:
        self._snapshot = snapshot

    def collect(self) -> Iterator[Metric]:
        """即使没有业务观测，也提供开关与诊断；未观测的业务时序不能冒充零值。"""
        yield GaugeMetricFamily(
            self.PREFIX + "metrics_enabled",
            "本进程是否启用指标记录。",
            value=int(self._snapshot.enabled),
        )
        diagnostics = CounterMetricFamily(
            self.PREFIX + "metrics_diagnostics_total",
            "本进程记录与导出指标时各类诊断的累计次数。",
            labels=("reason",),
        )
        for reason, count in self._snapshot.diagnostics.model_dump().items():
            diagnostics.add_metric((reason,), count)
        yield diagnostics

        grouped: dict[MetricName, list[MetricSeries]] = defaultdict(list)
        for series in self._snapshot.series:
            grouped[series.name].append(series)
        for name, entries in grouped.items():
            yield self._family(name, entries)

    def _family(self, name: MetricName, entries: Sequence[MetricSeries]) -> Metric:
        definition = DEFINITIONS[name]
        metric_name = self.PREFIX + name.value
        labels = definition.label_names
        if definition.kind == MetricKind.COUNTER:
            counter = CounterMetricFamily(metric_name, f"{name.value} 的累计值。", labels=labels)
            for entry in entries:
                counter.add_metric(entry.labels, entry.total)
            return counter
        if definition.kind == MetricKind.GAUGE:
            gauge = GaugeMetricFamily(metric_name, f"{name.value} 的最近观测值。", labels=labels)
            for entry in entries:
                gauge.add_metric(entry.labels, entry.value)
            return gauge

        histogram = HistogramMetricFamily(
            metric_name, f"{name.value} 的耗时分布（秒）。", labels=labels
        )
        bounds = (*map(floatToGoString, self._snapshot.duration_bounds), "+Inf")
        for entry in entries:
            # 快照按互斥区间计数，Prometheus 的 le 桶是前缀和；+Inf 同时决定 _count。
            buckets = list(zip(bounds, accumulate(entry.buckets), strict=True))
            histogram.add_metric(entry.labels, buckets, sum_value=entry.total)
        return histogram


def render_prometheus(snapshot: MetricsSnapshot) -> bytes:
    """将当前进程的有效快照编码为 Prometheus 0.0.4 文本，不访问服务或全局注册表。"""
    registry = CollectorRegistry()
    registry.register(_SnapshotCollector(snapshot))
    return generate_latest(registry)
