"""确定性报告的窄事实与输出契约；事实由已授权服务构造，禁止作为工具入参。"""

from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from agent_platform.modules.history.contracts import HistorySelection
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.models import RunStatus


class ReportLimits:
    """单报告计算和序列化的固定上限，不承诺等同数据库扫描上限。"""

    RATIO_DECIMAL_PLACES: Final = 12
    MILLISECOND_DECIMAL_PLACES: Final = 3
    MEAN_MILLISECOND_DECIMAL_PLACES: Final = 6
    MICROSECONDS_PER_SECOND: Final = 1000000
    MICROSECONDS_PER_MILLISECOND: Final = 1000
    SECONDS_PER_DAY: Final = 86400
    BATCH_SIZE: Final = 10
    MAX_GRAPH_BYTES: Final = 262144
    MAX_TRACE_BYTES: Final = 262144
    MAX_ARTIFACTS: Final = 10
    MAX_ARTIFACT_BYTES: Final = 16384
    MAX_SAMPLES: Final = 100
    MAX_NODES: Final = 256
    MAX_FIELDS: Final = 1024
    MAX_PATH_DEPTH: Final = 16
    MAX_SNAPSHOT_KEYS: Final = 256
    MAX_RESULT_BYTES: Final = 262144
    MAX_RESULT_SET_BYTES: Final = 8388608
    MAX_REPORT_BYTES: Final = 1048576


ReportQuality = Literal["OK", "MISSING", "STALE", "ERROR", "SKIPPED", "UNKNOWN"]
PathSegment = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w-]+$")]


class ReportQuery(HistorySelection):
    """只接受已有回放与受限对象键路径；身份、计数和标签不能由调用者提供。"""

    replay_run_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        min_length=1, max_length=ReportLimits.MAX_SAMPLES
    )
    decision_path: list[PathSegment] | None = Field(
        default=None, min_length=1, max_length=ReportLimits.MAX_PATH_DEPTH
    )

    @model_validator(mode="after")
    def unique_replays(self) -> "ReportQuery":
        """重复回放不是额外样本，拒绝后再读取持久证据。"""
        if len(set(self.replay_run_ids)) != len(self.replay_run_ids):
            raise ValueError("回放运行不能重复")
        return self


class FixedReportModel(StrictModel):
    """对象字段只读；内部 JSON 仍只在本次计算中使用，不作为共享可变缓存。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportVersion(FixedReportModel):
    """源运行的固定版本，未发布模拟可以只有候选身份。"""

    policy_version: int | None = Field(default=None, ge=1)
    candidate_change_id: str | None = None
    candidate_revision: int | None = Field(default=None, ge=1)
    bundle_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class ReportNodeFact(FixedReportModel):
    """每个固定取数/特征/名单节点的一条投影，不包含输出值。

    无匹配 trace、重复 trace 或不认识的状态由投影层设为 UNKNOWN。
    fields 是固定声明字段逐项对应的状态；旧图没有声明时保持空并将
    field_contract_known 设为 False，不能据此声称没有缺失字段。
    """

    node_id: str = Field(min_length=1, max_length=64)
    kind: Literal["data", "feature", "list_lookup"]
    status: ReportQuality = "UNKNOWN"
    fields: tuple[ReportQuality, ...] = Field(default=(), max_length=ReportLimits.MAX_FIELDS)
    field_contract_known: bool = False


class ReportRunFact(FixedReportModel):
    """仅供统计的固定运行事实；时间由 ORM 的 UTC 语义显式转换后传入。

    nodes=None 表示固定图无法可靠识别，空元组表示已知没有相关节点。
    trace_truncated 不抹掉已知节点证据；遗漏节点必须单独投影 UNKNOWN。
    result_available=False 表示投影受限或未持久化，不能用空对象补齐。
    """

    run_id: str = Field(min_length=1, max_length=36)
    policy_id: str = Field(min_length=1, max_length=36)
    kind: Literal["RULE", "SIMULATION", "REPLAY"]
    status: RunStatus
    version: ReportVersion
    created_at: AwareDatetime
    completed_at: AwareDatetime | None
    result: JsonObject | None
    result_available: bool
    nodes: tuple[ReportNodeFact, ...] | None = Field(max_length=ReportLimits.MAX_NODES)
    trace_truncated: bool = False
    snapshot_keys: tuple[Annotated[str, Field(max_length=200)], ...] = Field(
        default=(), max_length=ReportLimits.MAX_SNAPSHOT_KEYS
    )
    snapshot_keys_truncated: bool = False


class ReportPair(FixedReportModel):
    """已核验回放 source_run_id 关联的一对固定事实。"""

    source: ReportRunFact
    replay: ReportRunFact
    source_run_id: str


class ReportRate(FixedReportModel):
    """分母为零时 ratio=null；比率最多12位小数，分子分母保持整数原值。"""

    numerator: int
    denominator: int
    ratio: float | None


class ReportQualitySummary(FixedReportModel):
    """状态率分母为固定节点/字段数；未知图与旧字段声明另行计数。"""

    nodes: dict[ReportQuality, ReportRate]
    fields: dict[ReportQuality, ReportRate]
    graph_unknown_runs: int
    field_contract_unknown_nodes: int
    truncated_trace_runs: int


class ReportTiming(FixedReportModel):
    """某状态端到端毫秒：总量3位小数、均值6位小数，不是节点求和。"""

    status: RunStatus
    samples: int
    available: int
    total_ms: float | None
    mean_ms: float | None


class ReportSide(FixedReportModel):
    """一侧所有样本的状态、失败率、质量和按状态分开的耗时。"""

    statuses: dict[RunStatus, int]
    failure_rate: ReportRate
    quality: ReportQualitySummary
    timing: list[ReportTiming]


class ReportEvidence(FixedReportModel):
    """不携带原始数据的固定引用，单样本耗时覆盖仍可追查。"""

    source_run_id: str
    replay_run_id: str
    baseline: ReportVersion
    replay_version: ReportVersion
    source_status: RunStatus
    replay_status: RunStatus
    source_elapsed_ms: float | None
    replay_elapsed_ms: float | None
    result_changed: bool | None
    decision_changed: bool | None
    excluded_reason: str | None
    source_snapshot_keys: tuple[str, ...]
    replay_snapshot_keys: tuple[str, ...]
    snapshot_keys_truncated: bool


class ReportLabels(FixedReportModel):
    """平台没有真实标签契约，任何计算分支都不能写入准确率或收益。"""

    status: Literal["NOT_AVAILABLE"] = "NOT_AVAILABLE"
    accuracy: None = None
    benefit: None = None


class HistoryReportStatistics(FixedReportModel):
    """不可变报告正文，明确选择性、未知证据和固定版本。"""

    schema_version: Literal[1] = 1
    selection: HistorySelection
    selection_method: Literal["EXPLICIT_RUNS"] = "EXPLICIT_RUNS"
    time_field: Literal["created_at"] = "created_at"
    interval: Literal["[start,end)"] = "[start,end)"
    sample_count: int
    comparison_mode: Literal["CANDIDATE", "ORIGINAL_RECHECK"]
    baselines: list[ReportVersion]
    candidate: ReportVersion | None
    decision_path: list[str] | None
    result_change: ReportRate
    decision_change: ReportRate | None
    result_unknown: int
    decision_unknown: int | None
    baseline: ReportSide
    replay: ReportSide
    evidence: list[ReportEvidence]
    labels: ReportLabels = Field(default_factory=ReportLabels)
    conclusion: Literal["行为差异与证据不足"] = "行为差异与证据不足"
    timing_note: Literal["回放复用快照，耗时差异不代表生产提速"] = (
        "回放复用快照，耗时差异不代表生产提速"
    )


class HistoryReportReference(FixedReportModel):
    """有界产物摘要；正文通过独立授权入口读取，不在计划列表复制。"""

    id: str
    report_digest: str
    created_at: AwareDatetime
    policy_id: str
    sample_count: int
    comparison_mode: Literal["CANDIDATE", "ORIGINAL_RECHECK"]


class HistoryReportDocument(FixedReportModel):
    """持久报告公开视图，不公开身份请求键或父会话内容。"""

    id: str
    report_digest: str
    created_at: AwareDatetime
    parent_run_id: str | None
    statistics: HistoryReportStatistics


class HistoryReportPage(FixedReportModel):
    """本人运行的有界产物目录；截断不代表其余产物不存在。"""

    items: list[HistoryReportReference]
    truncated: bool
    limit: Literal[10] = 10
