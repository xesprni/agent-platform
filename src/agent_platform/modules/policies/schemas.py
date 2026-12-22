"""不可变策略包的边界模型；配置和凭据分离，所有资源限制显式且有上界。"""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, field_validator, model_validator
from pydantic import JsonValue as JsonValue

from agent_platform.modules.lists.contracts import PolicyListBinding
from agent_platform.modules.policies.contract_version import (
    require_current_evidence,
    require_current_policy,
)
from agent_platform.modules.policies.feature_contracts import (
    FeatureDefinition,
    FeatureEvidence,
    TemporalParameter,
)
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputs
from agent_platform.modules.policies.llm.contracts import (
    LlmLimits,
    PolicyAssetBinding,
    PolicyLlmConfig,
)
from agent_platform.modules.policies.output_contracts import OutputLimits, ResultOutput
from agent_platform.modules.workflows.contracts import (
    WorkflowAgentConfig,
    WorkflowKnowledgeConfig,
    WorkflowPolicyConfig,
    WorkflowToolConfig,
)
from agent_platform.shared.schemas import JsonObject as JsonObject
from agent_platform.shared.schemas import StrictModel as StrictModel

DorisMajorVersion = Literal[2, 4]


class NodeKind(StrEnum):
    """平台图节点类型；纯规则 JDM 由独立 ZEN 适配器消费。"""

    CONTEXT = "context"
    DATA = "data"
    LIST_LOOKUP = "list_lookup"
    KNOWLEDGE = "knowledge"
    FEATURE = "feature"
    RULESET = "ruleset"
    LLM = "llm"
    POLICY = "policy"
    TOOL = "tool"
    AGENT = "agent"
    AGGREGATE = "aggregate"
    BRANCH = "branch"
    MERGE = "merge"
    OUTPUT = "output"


class QualityStatus(StrEnum):
    """数据质量与业务结论互不混用。"""

    OK = "OK"
    MISSING = "MISSING"
    STALE = "STALE"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


class ConnectionConfig(StrictModel):
    """非秘密连接参数；超时单位秒，池额度为每个进程的分配值。

    SQL Server 使用与其他 SQL 来源相同的 host/port/database 和池参数，
    连接驱动及 ODBC TLS 选项由服务端固定，凭据不进入此模型。

    doris_version 固定连接声明的主版本；旧配置未声明时必须省略序列化字段，
    避免添加 null 改写历史快照摘要、池身份或已保存执行回执的输入指纹。
    """

    redis_database: int = Field(default=0, ge=0, le=255)
    kafka_bootstrap_servers: list[str] = Field(default_factory=list, max_length=20)
    kafka_security_protocol: Literal["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"] = "PLAINTEXT"
    kafka_sasl_mechanism: Literal["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"] = "PLAIN"
    host: str | None = None
    port: int = Field(default=3306, ge=1, le=65535)
    database: str | None = None
    doris_version: DorisMajorVersion | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Doris 主版本2或4；旧未声明配置保持缺省，不推断实际源版本",
    )
    base_url: str | None = None
    tls: bool = True
    ca_file: str | None = None
    pool_size: int = Field(default=5, ge=1, le=100)
    max_overflow: int = Field(default=0, ge=0, le=100)
    pool_timeout_seconds: float = Field(default=5, gt=0, le=120)
    connect_timeout_seconds: float = Field(default=5, gt=0, le=120)
    read_timeout_seconds: float = Field(default=10, gt=0, le=300)
    pool_recycle_seconds: int = Field(default=1800, ge=30, le=86400)
    pool_pre_ping: bool = True
    http_max_connections: int | None = Field(default=None, ge=1, le=200)
    http_max_keepalive_connections: int | None = Field(default=None, ge=0, le=200)
    keepalive_expiry_seconds: float = Field(default=5, gt=0, le=3600)
    write_timeout_seconds: float | None = Field(default=None, gt=0, le=300)
    source_max_connections: int = Field(default=200, ge=1, le=1000)
    source_max_concurrency: int = Field(default=200, ge=1, le=1000)
    drain_timeout_seconds: float = Field(default=30, gt=0, le=300)

    @field_validator("ca_file")
    @classmethod
    def validate_ca_file_path(cls, value: str | None) -> str | None:
        """CA 文件只能使用绝对路径，真实目录边界由部署 Settings 再校验。"""
        if value is not None and not Path(value).is_absolute():
            raise ValueError("ca_file 必须使用绝对路径")
        return value

    def validate_kind(self, kind: str) -> None:
        """Doris 版本只允许用于 Doris；显式 null 也不能混入其他协议配置。"""
        if kind != "doris" and "doris_version" in self.model_fields_set:
            raise ValueError("doris_version 仅适用于 Doris 连接")
        if kind == "sqlserver":
            # ODBC Driver 18 只使用系统证书库。把任意 ca_file 交给驱动会绕过
            # 受控 CA 目录校验，也会令同一快照在不同驱动环境得到不同信任根。
            if self.ca_file is not None:
                raise ValueError("SQL Server 使用系统证书库，不支持 ca_file")
            host = self.host or ""
            database = self.database or ""
            if not host or any(char in host + database for char in "\x00\r\n;{}\\"):
                raise ValueError("SQL Server host/database 含非法连接字符")
            if not re.fullmatch(r"[A-Za-z0-9._:-]+", host):
                raise ValueError("SQL Server host 必须是主机名或 IP 地址")
            if database and not re.fullmatch(r"[A-Za-z0-9_$.-]+", database):
                raise ValueError("SQL Server database 含非法连接字符")

    def capacity(self, kind: str) -> int:
        """返回单池连接容量；HTTP 未显式配置时兼容原 SQL 风格额度。"""
        if kind in {"http", "clickhouse"} and self.http_max_connections is not None:
            return self.http_max_connections
        return self.pool_size + self.max_overflow

    @model_validator(mode="after")
    def validate_pool_limits(self) -> ConnectionConfig:
        """HTTP 空闲连接不能多于总连接；来源总额须容纳至少一个所声明的池。"""
        http_capacity = self.capacity("http")
        keepalive = self.http_max_keepalive_connections
        if keepalive is not None and keepalive > http_capacity:
            raise ValueError("HTTP keepalive 连接数不能超过总连接数")
        return self


class ConnectionSnapshot(StrictModel):
    """随 bundle 固定连接版本，secret_ref 仅为服务端可解析的引用。"""

    id: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)
    kind: Literal[
        "sql",
        "doris",
        "postgresql",
        "sqlserver",
        "clickhouse",
        "starrocks",
        "http",
        "redis",
        "kafka",
    ]
    config: ConnectionConfig
    secret_ref: str | None = None

    @model_validator(mode="after")
    def validate_endpoint(self) -> ConnectionSnapshot:
        """连接类型必须具备对应地址，不接受嵌入凭据的 URL。"""
        from urllib.parse import urlsplit

        self.config.validate_kind(self.kind)
        if self.config.capacity(self.kind) > self.config.source_max_connections:
            raise ValueError("单池容量不能超过来源总连接预算")
        if self.kind == "http":
            url = urlsplit(self.config.base_url or "")
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username
                or url.password
            ):
                raise ValueError("HTTP 连接必须提供不含凭据的 http(s) base_url")
            if url.query or url.fragment:
                raise ValueError("base_url 不能包含查询参数或片段")
        elif self.kind == "kafka":
            if not self.config.kafka_bootstrap_servers or any(
                not address or "://" in address or "@" in address
                for address in self.config.kafka_bootstrap_servers
            ):
                raise ValueError("Kafka 必须提供不含凭据的 broker 地址列表")
        elif not self.config.host:
            raise ValueError("SQL/Doris/PostgreSQL/SQL Server 连接必须提供 host；database 仅为可选默认命名空间")
        return self


class QualityPolicy(StrictModel):
    """缺失/陈旧策略由版本固定；水位字段表示来源已完整摄入的时刻。"""

    required: bool = True
    max_age_seconds: int | None = Field(default=None, ge=0, le=31536000)
    watermark_path: str | None = None
    require_watermark: bool = False


class DataOperation(StrictModel):
    """发布时冻结的参数化只读取数操作，输出路径从 rows 或 HTTP JSON 提取。"""

    revision: int = Field(default=1, ge=1)
    connection_ref: str = Field(
        description="当前候选 connections 中的别名；不是连接UUID、数据库名或表名。先读取候选核对，缺失时须显式授权绑定"
    )
    query: str | None = None
    path: str | None = None
    method: Literal["GET", "POST"] = "GET"
    read_only: Literal[True] = True
    timeout_seconds: float = Field(default=10, gt=0, le=300)
    max_rows: int = Field(default=1000, ge=1, le=10000)
    max_bytes: int = Field(default=1048576, ge=1, le=10485760)
    outputs: dict[str, str] = Field(
        default_factory=dict,
        description="命名输出到原始响应路径的映射；每个键必须在 features 中有且仅有一份声明",
    )
    features: dict[str, FeatureDefinition] = Field(
        default_factory=dict,
        description="键集合必须与 outputs 完全一致；外部数据声明真实 source 时间路径，禁止伪造来源时间",
    )
    time_parameters: dict[str, TemporalParameter] = Field(
        default_factory=dict,
        description="滚动窗口须绑定对应特征的 window_start/window_end 参数；运行时注入带时区ISO日期时间字符串，input_schema应声明string，SQL须显式转换到来源列的时间口径并消费参数，不用模型猜测当前时间",
    )
    input_schema: JsonObject = Field(default_factory=dict)
    output_schema: JsonObject = Field(default_factory=dict)
    quality: QualityPolicy = Field(default_factory=QualityPolicy)


class BranchLimits:
    """控制配置与节点图共同受限，避免无界条件求值。"""

    MAX_CASES: Final = 32
    MAX_LABEL_CHARS: Final = 100
    MAX_EXPRESSION_CHARS: Final = 8192


class BranchCase(StrictModel):
    """按列表顺序首次命中的条件出口；表达式只读取本节点局部绑定。"""

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=BranchLimits.MAX_LABEL_CHARS)
    condition: str = Field(min_length=1, max_length=BranchLimits.MAX_EXPRESSION_CHARS)


class BranchDefaultCase(StrictModel):
    """全部条件为假时的唯一出口，不接受条件表达式。"""

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=BranchLimits.MAX_LABEL_CHARS)


class BranchConfig(StrictModel):
    """互斥首次命中配置，不支持 collect 或隐式默认结果。"""

    cases: list[BranchCase] = Field(min_length=1, max_length=BranchLimits.MAX_CASES)
    default_case: BranchDefaultCase


class MergeCase(StrictModel):
    """所选出口的字段映射；其他出口的输入不得提前解析。"""

    case_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    bindings: dict[str, str]


class MergeConfig(StrictModel):
    """与一个条件分支配对，所有路径映射产生统一输出字段。"""

    branch_ref: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    cases: list[MergeCase] = Field(min_length=2, max_length=BranchLimits.MAX_CASES + 1)


class NodeConfig(StrictModel):
    """具名节点配置；when 和 expressions 仅接受 ZEN 表达式。"""

    display_name: str | None = Field(default=None, max_length=100, exclude_if=lambda value: value is None)
    capability_description: str | None = Field(default=None, max_length=500, exclude_if=lambda value: value is None)
    operation_ref: str | None = None
    list_ref: str | None = Field(
        default=None,
        description="名单绑定名；名单节点输出的 matched 表示是否命中，成员字段位于 values 中",
    )
    rule_ref: str | None = None
    knowledge: WorkflowKnowledgeConfig | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    policy: WorkflowPolicyConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    tool: WorkflowToolConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    agent: WorkflowAgentConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    llm: PolicyLlmConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    branch: BranchConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    merge: MergeConfig | None = Field(default=None, exclude_if=lambda value: value is None)
    expressions: dict[str, str] = Field(
        default_factory=dict,
        description="ZEN命名表达式，只读取本节点 bindings 提供的局部输入名，不直接读取全局 nodes/request；逻辑使用 and/or/not，不使用 &&/||；支持 != 和 condition ? a : b。Feature节点须为每个键在 features 中声明类型、单位、窗口及来源",
    )
    features: dict[str, FeatureDefinition] = Field(
        default_factory=dict,
        description="仅Feature节点可声明，键集合必须与 expressions 完全一致；派生来源须对应全部输入绑定",
    )
    when: str | None = Field(
        default=None,
        description="可空的ZEN执行条件，只读取本节点bindings局部输入；逻辑使用 and/or/not，不使用 &&/||",
    )
    inherit_input_from: str | None = Field(
        default=None,
        pattern=r"^(?:[A-Za-z][A-Za-z0-9_-]{0,63})?$",
        exclude_if=lambda value: value is None,
        description="规则集节点继承完整上游输出；空字符串表示尚未选择来源，null 表示字段映射。",
    )
    input_schema: JsonObject = Field(
        default_factory=dict,
        description="消费输入的JSON Schema；绑定已声明特征时，properties中对应字段须声明与来源一致的类型和 x-feature-unit，不能靠移动表达式绕过单位校验",
    )
    output_schema: JsonObject = Field(default_factory=dict)
    quality: QualityPolicy = Field(default_factory=QualityPolicy)


class PolicyNode(StrictModel):
    """bindings 显式声明取值来源，同时构成隐含数据依赖。"""

    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    kind: NodeKind
    config: NodeConfig = Field(default_factory=NodeConfig)
    bindings: dict[str, str] = Field(
        default_factory=dict,
        description="显式映射：局部输入名对应 request.<字段> 或 nodes.<节点>.<字段>。Context节点只输出显式绑定；缺失路径会被拒绝，JSON Schema.default不会自动补值。输出节点应逐字段绑定并符合策略顶层output_schema",
    )


class PolicyEdge(StrictModel):
    """控制依赖边；数据绑定依赖会由 Compiler 自动补齐。"""

    source: str
    target: str
    source_case: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$",
        description="仅条件分支控制边填写，引用该分支的条件或默认出口 ID",
    )


class PolicyGraph(StrictModel):
    """单运行内有界无环图。"""

    nodes: list[PolicyNode] = Field(min_length=1, max_length=256)
    edges: list[PolicyEdge] = Field(default_factory=list, max_length=2048)
    control_flow_version: Literal[1] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="使用 branch/merge 时必须显式为整数 1；旧图缺省不补值",
    )

    @field_validator("control_flow_version", mode="before")
    @classmethod
    def validate_control_version(cls, value: object) -> object:
        """版本不接受布尔、浮点或数字字符串的隐式提升。"""
        if value is not None and (type(value) is not int or value != 1):
            raise ValueError("控制流版本必须为整数 1")
        return value


class PolicyFallbackLimits:
    """单兜底对象的固定上界；终态另受可信运行 payload 预算约束。"""

    MAX_RESULT_BYTES: Final = 1024 * 1024


class PolicyFallback(StrictModel):
    """静态决策和可选的业务编号字段。编号只能在终态从本次运行受理的身份填入。"""

    result: JsonObject
    business_id_field: str | None = Field(
        default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$",
        exclude_if=lambda value: value is None,
        description="将本次运行的 business_id 写入此顶层结果字段",
    )

    @model_validator(mode="after")
    def distinct_identity_field(self) -> PolicyFallback:
        if self.business_id_field in self.result:
            raise ValueError("业务编号字段不能同时配置为静态兜底值")
        return self

    @model_validator(mode="before")
    @classmethod
    def validate_json(cls, value: object) -> object:
        """合法 JSON 与现有单结果 1 MiB 默认预算一致，避免序列化把 NaN 变成 null。"""
        from agent_platform.shared.json import canonical_json

        try:
            encoded = canonical_json(value).encode("utf-8")
        except (ValueError, TypeError, UnicodeError) as error:
            raise ValueError("兜底结果必须是可持久化的有限 JSON") from error
        if len(encoded) > PolicyFallbackLimits.MAX_RESULT_BYTES:
            raise ValueError("兜底结果超过 1 MiB 预算")
        return value


class PolicyBundle(StrictModel):
    """可序列化策略版本；完整规则/操作/连接随包固定，不读取 latest。"""

    schema_version: Literal[2]
    kafka_inputs: KafkaInputs | None = Field(default=None, exclude_if=lambda value: value is None)
    outputs: list[ResultOutput] = Field(default_factory=list, max_length=OutputLimits.MAX_TARGETS)
    graph: PolicyGraph
    rules: dict[str, JsonObject] = Field(default_factory=dict)
    operations: dict[str, DataOperation] = Field(default_factory=dict)
    connections: dict[str, ConnectionSnapshot] = Field(default_factory=dict)
    list_bindings: dict[str, PolicyListBinding] = Field(default_factory=dict, max_length=256)
    model_bindings: dict[str, PolicyAssetBinding] = Field(default_factory=dict, max_length=LlmLimits.MAX_BINDINGS, exclude_if=lambda value: not value)
    skill_bindings: dict[str, PolicyAssetBinding] = Field(default_factory=dict, max_length=LlmLimits.MAX_BINDINGS, exclude_if=lambda value: not value)
    input_schema: JsonObject = Field(default_factory=dict)
    output_schema: JsonObject = Field(default_factory=dict)
    fallback: PolicyFallback | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="可选执行异常兜底，实际结果与绑定的业务编号均须符合 output_schema",
    )

    @model_validator(mode="after")
    def validate_fallback(self) -> PolicyBundle:
        """保存边界也验证兜底，不能仅等待发布；沿用编译器受限 Schema 校验。"""
        if self.fallback is not None:
            from agent_platform.modules.policies.fallback_validation import validate_fallback_output
            from agent_platform.shared.contracts import DomainError

            try:
                validate_fallback_output(self.fallback, self.output_schema)
            except DomainError as error:
                raise ValueError(f"兜底结果无效：{error.message}") from error
        return self

    @model_validator(mode="before")
    @classmethod
    def current_contract(cls, value: object) -> object:
        """原始版本先验证，不能让默认值或类型转换把旧包当作当前包。"""
        require_current_policy(value)
        return value


class DataEnvelope(StrictModel):
    """持久化采集证据；先写 SnapshotStore 再交给下游规则消费。"""

    value: JsonObject
    status: QualityStatus
    operation_revision: int
    connection_revision: int
    input_digest: str
    captured_at: datetime
    as_of_time: datetime
    source_watermark: datetime | None = None
    error_code: str | None = None
    truncated: bool = False
    evidence_schema_version: Literal[2]
    operation_digest: str | None = None
    connection_digest: str | None = None
    field_evidence: dict[str, FeatureEvidence] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def current_contract(cls, value: object) -> object:
        """未知旧来源证据不能静默补上当前版本标记。"""
        require_current_evidence(value)
        return value
