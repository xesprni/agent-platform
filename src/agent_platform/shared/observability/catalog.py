"""固定指标目录及合法标签形状；禁止注册任意用户字段或自由字符串。"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from agent_platform.shared.observability.contracts import (
    CheckpointLabels,
    CheckpointOperation,
    ConflictReason,
    Degradation,
    FieldLabels,
    MetricLabels,
    MetricName,
    NodeKind,
    NodeLabels,
    NodeQuality,
    Outcome,
    PublicationAction,
    PublicationLabels,
    RunKind,
    RunLabels,
    SourceKind,
    SourceLabels,
    ToolFamily,
    ToolLabels,
    Workload,
)


class MetricKind(StrEnum):
    COUNTER = "counter"
    HISTOGRAM = "histogram"
    GAUGE = "gauge"


class MetricsLimits:
    """有限桶和计数界限；最后一桶为大于最大边界，不使用JSON Infinity。"""

    DURATION_BOUNDS: Final = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60)
    MAX_COUNTER: Final = 2**53 - 1
    MAX_VALUE: Final = 1e15
    MAX_SERIES: Final = 2048


@dataclass(frozen=True)
class MetricDefinition:
    """一个指标只接受一种窄标签类，label枚举顺序也是稳定导出顺序。"""

    kind: MetricKind
    labels_type: (
        type[SourceLabels]
        | type[PublicationLabels]
        | type[RunLabels]
        | type[NodeLabels]
        | type[FieldLabels]
        | type[CheckpointLabels]
        | type[ToolLabels]
    )
    enums: tuple[type[StrEnum], ...]

    @property
    def label_names(self) -> tuple[str, ...]:
        return tuple(field.name for field in fields(self.labels_type))

    def values(self, labels: MetricLabels) -> tuple[str, ...] | None:
        """不字符串化未知对象，避免把秘密或任意ID变为新标签。"""
        if type(labels) is not self.labels_type:
            return None
        values = tuple(getattr(labels, field) for field in self.label_names)
        if any(type(value) is not enum for value, enum in zip(values, self.enums, strict=True)):
            return None
        return tuple(value.value for value in values)

    def accepts(self, values: tuple[str, ...]) -> bool:
        """离线不可信JSON只允许同一固定枚举，不借导入任意类扩展。"""
        return len(values) == len(self.enums) and all(
            value in {member.value for member in enum}
            for value, enum in zip(values, self.enums, strict=True)
        )


_SOURCE = (SourceLabels, (SourceKind, Workload, Outcome))
_RUN = (RunLabels, (RunKind, Outcome))
DEFINITIONS: Final[Mapping[MetricName, MetricDefinition]] = MappingProxyType(
    {
        MetricName.CHECKPOINT_CALLS: MetricDefinition(
            MetricKind.COUNTER, CheckpointLabels, (CheckpointOperation, Outcome)
        ),
        MetricName.CHECKPOINT_SECONDS: MetricDefinition(
            MetricKind.HISTOGRAM, CheckpointLabels, (CheckpointOperation, Outcome)
        ),
        MetricName.TOOL_CALLS: MetricDefinition(
            MetricKind.COUNTER, ToolLabels, (ToolFamily, Outcome)
        ),
        MetricName.TOOL_SECONDS: MetricDefinition(
            MetricKind.HISTOGRAM, ToolLabels, (ToolFamily, Outcome)
        ),
        MetricName.FIELD_QUALITY: MetricDefinition(
            MetricKind.COUNTER, FieldLabels, (NodeKind, NodeQuality, Degradation)
        ),
        MetricName.NEVER_DISPATCHED_SAMPLE: MetricDefinition(MetricKind.GAUGE, *_RUN),
        MetricName.REDISPATCH_DUE_SAMPLE: MetricDefinition(MetricKind.GAUGE, *_RUN),
        MetricName.QUEUE_SAMPLE_TRUNCATED: MetricDefinition(MetricKind.GAUGE, *_RUN),
        MetricName.DISPATCH_SELECTED: MetricDefinition(MetricKind.COUNTER, *_RUN),
        MetricName.BROKER_SEND_CALLS: MetricDefinition(MetricKind.COUNTER, *_RUN),
        MetricName.BROKER_SEND_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_RUN),
        MetricName.NODE_QUALITY: MetricDefinition(
            MetricKind.COUNTER, NodeLabels, (NodeKind, NodeQuality)
        ),
        MetricName.NODE_SECONDS: MetricDefinition(
            MetricKind.HISTOGRAM, NodeLabels, (NodeKind, NodeQuality)
        ),
        MetricName.SOURCE_CALLS: MetricDefinition(MetricKind.COUNTER, *_SOURCE),
        MetricName.SOURCE_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_SOURCE),
        MetricName.POOL_WAIT_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_SOURCE),
        MetricName.PUBLICATION_CONFLICTS: MetricDefinition(
            MetricKind.COUNTER, PublicationLabels, (PublicationAction, ConflictReason)
        ),
        MetricName.RUN_FIRST_QUEUE_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_RUN),
        MetricName.RUN_READY_WAIT_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_RUN),
        MetricName.RUN_END_TO_END_SECONDS: MetricDefinition(MetricKind.HISTOGRAM, *_RUN),
        MetricName.RUN_TERMINALS: MetricDefinition(MetricKind.COUNTER, *_RUN),
        MetricName.READY_UNCLAIMED_SAMPLE: MetricDefinition(MetricKind.GAUGE, *_RUN),
    }
)
