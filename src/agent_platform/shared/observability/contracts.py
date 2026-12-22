"""进程遥测窄契约：标签为封闭枚举，运行/租户/查询标识不进入时序。"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class MetricName(StrEnum):
    """固定目录名称；定义存在不代表该运行时已接入。"""

    FIELD_QUALITY = "field_quality_total"
    CHECKPOINT_CALLS = "checkpoint_calls_total"
    CHECKPOINT_SECONDS = "checkpoint_call_seconds"
    TOOL_CALLS = "tool_calls_total"
    TOOL_SECONDS = "tool_call_seconds"
    NEVER_DISPATCHED_SAMPLE = "never_dispatch_attempted_sample"
    REDISPATCH_DUE_SAMPLE = "redispatch_due_sample"
    QUEUE_SAMPLE_TRUNCATED = "queue_sample_truncated"
    DISPATCH_SELECTED = "dispatch_selected_total"
    BROKER_SEND_CALLS = "broker_send_calls_total"
    BROKER_SEND_SECONDS = "broker_send_call_seconds"
    NODE_QUALITY = "node_quality_total"
    NODE_SECONDS = "node_seconds"
    SOURCE_CALLS = "source_calls_total"
    SOURCE_SECONDS = "source_call_seconds"
    POOL_WAIT_SECONDS = "pool_wait_seconds"
    PUBLICATION_CONFLICTS = "publication_conflicts_total"
    RUN_FIRST_QUEUE_SECONDS = "run_first_queue_seconds"
    RUN_READY_WAIT_SECONDS = "run_ready_wait_seconds"
    RUN_END_TO_END_SECONDS = "run_end_to_end_seconds"
    RUN_TERMINALS = "run_terminals_total"
    READY_UNCLAIMED_SAMPLE = "ready_unclaimed_sample"


class ProcessRole(StrEnum):
    API = "api"
    MCP = "mcp"
    WORKER = "worker"
    CONTROL = "control"
    EMBEDDED = "embedded"


class Outcome(StrEnum):
    SUCCESS = "success"
    ERROR = "error"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class SourceKind(StrEnum):
    SQL = "sql"
    POSTGRESQL = "postgresql"
    SQLSERVER = "sqlserver"
    CLICKHOUSE = "clickhouse"
    STARROCKS = "starrocks"
    DORIS = "doris"
    HTTP = "http"
    REDIS = "redis"
    KAFKA = "kafka"


class Workload(StrEnum):
    ONLINE = "rule.online"
    REPLAY = "rule.replay"
    ANALYSIS = "agent.analysis"
    CONNECTION_TEST = "connection.test"
    DELIVERY = "result.delivery"
    OTHER = "other"


class PublicationAction(StrEnum):
    PUBLISH = "publish"
    ROLLBACK = "rollback"


class ConflictReason(StrEnum):
    BASE_VERSION = "base_version"
    REVISION = "revision"
    IDEMPOTENCY = "idempotency"


class RunKind(StrEnum):
    RULE = "RULE"
    AGENT = "AGENT"
    SIMULATION = "SIMULATION"
    REPLAY = "REPLAY"
    SCHEDULE = "SCHEDULE"


class NodeKind(StrEnum):
    """遥测封闭投影，按领域枚举value映射，不依赖策略模块。"""

    CONTEXT = "context"
    DATA = "data"
    LIST_LOOKUP = "list_lookup"
    KNOWLEDGE = "knowledge"
    LLM = "llm"
    POLICY = "policy"
    TOOL = "tool"
    AGENT = "agent"
    FEATURE = "feature"
    RULESET = "ruleset"
    AGGREGATE = "aggregate"
    BRANCH = "branch"
    MERGE = "merge"
    OUTPUT = "output"


class NodeQuality(StrEnum):
    """仅整个节点结果；字段降级不冒充全节点失败。"""

    OK = "OK"
    MISSING = "MISSING"
    STALE = "STALE"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


class Degradation(StrEnum):
    """字段是否被允许为空或继承降级来源，独立于节点最终质量。"""

    DEGRADED = "degraded"
    NORMAL = "normal"


class CheckpointOperation(StrEnum):
    """锁版 SDK 的运行时持久化操作；部署 setup 不属于运行指标。"""

    GET = "get"
    LIST = "list"
    PUT = "put"
    PUT_WRITES = "put_writes"
    DELETE = "delete"


class ToolFamily(StrEnum):
    """工具观测只保留受控家族；MCP 动态名称不成为标签。"""

    RULES = "rules"
    DORIS = "doris"
    MCP = "mcp"
    FILES = "files"
    OTHER = "other"


@dataclass(frozen=True, kw_only=True)
class CheckpointLabels:
    """不包含线程、checkpoint、task、namespace 或数据库信息。"""

    operation: CheckpointOperation
    outcome: Outcome


@dataclass(frozen=True, kw_only=True)
class ToolLabels:
    """不包含工具名称、调用标识、参数、结果或异常正文。"""

    family: ToolFamily
    outcome: Outcome


@dataclass(frozen=True, kw_only=True)
class FieldLabels:
    """只统计字段证据条数，不携带字段名、表达式、类型名称或源标识。"""

    node_kind: NodeKind
    quality: NodeQuality
    degradation: Degradation


@dataclass(frozen=True, kw_only=True)
class NodeLabels:
    """不包含节点ID、字段名、运行或版本标识。"""

    node_kind: NodeKind
    quality: NodeQuality


@dataclass(frozen=True, kw_only=True)
class SourceLabels:
    """源计时包含池拿取/探活/读取；动态工作负载在调用边界映射OTHER。"""

    source_kind: SourceKind
    workload: Workload
    outcome: Outcome


@dataclass(frozen=True, kw_only=True)
class PublicationLabels:
    """统计冲突尝试，不代表去重后的资源数。"""

    action: PublicationAction
    reason: ConflictReason


@dataclass(frozen=True, kw_only=True)
class RunLabels:
    """只含运行类型和结果类别；没有私有会话、用户或Run标识。"""

    run_kind: RunKind
    outcome: Outcome


MetricLabels = (
    SourceLabels
    | PublicationLabels
    | RunLabels
    | NodeLabels
    | FieldLabels
    | CheckpointLabels
    | ToolLabels
)


@dataclass(frozen=True, kw_only=True)
class Observation:
    """具名观测值；counter为非负增量、duration为秒、gauge为当前样本值。"""

    name: MetricName
    labels: MetricLabels
    value: float = 1


class MetricsRecorder(Protocol):
    """注入能力只接收纯标量，不拥有事务、I/O或业务对象。"""

    def observe(self, observation: Observation) -> None:
        """有限内存内记录；无效输入计诊断，不打印内容或抛入业务流程。"""
        ...


class MetricsOptions(BaseModel):
    """每进程硬上限；由装配方配置，不能从模型或业务请求传入。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    enabled: bool = True
    max_series: int = Field(default=256, ge=1, le=2048)
    max_chunk_bytes: int = Field(default=65536, ge=1024, le=65536)
    max_snapshot_bytes: int = Field(default=1048576, ge=1024, le=1048576)
