"""接受请求与 Worker 领取契约，内部身份不允许客户端覆盖。"""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.shared.contracts import ExecutionContext

EvaluationRequestId = Annotated[str, Field(min_length=1, max_length=120)]
EvaluationSubjectId = Annotated[str, Field(min_length=1, max_length=160)]


class RunLimits:
    """接受与恢复共用的有限运行时限；单位为秒，独立于具体执行模块。"""

    SCAN_ACCEPT_BATCH: Final = 32
    MAX_DEADLINE_SECONDS: Final = 86400


class RunSourceKind(StrEnum):
    """由可信入口固定运行来源，历史缺失值不推测。"""

    UNKNOWN = "UNKNOWN"
    HTTP = "HTTP"
    WEBSOCKET = "WEBSOCKET"
    KAFKA = "KAFKA"
    SCHEDULE = "SCHEDULE"
    REPROCESS = "REPROCESS"


@dataclass(frozen=True, kw_only=True)
class RunOrigin:
    """内部来源上下文，不暴露给评估 HTTP 或模型输入。"""

    kind: RunSourceKind = RunSourceKind.UNKNOWN
    message_id: str | None = None
    run_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class PolicyEvaluationTarget:
    """可信入口固定的策略目标；普通 HTTP 评估正文不能填写此对象。"""

    policy_id: str


class EvaluationCommand(BaseModel):
    """新评估必须有独立业务编号，事件时间含时区；data 保留原始业务输入。"""

    model_config = ConfigDict(extra="forbid")
    request_id: EvaluationRequestId
    business_id: BusinessId
    scenario: str = Field(min_length=1, max_length=120)
    subject_id: EvaluationSubjectId
    event_time: datetime
    data: dict[str, Any]

    @field_validator("event_time")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """拒绝无时区时间，防止历史窗口因部署区域变化。"""
        if value.tzinfo is None:
            raise ValueError("event_time 必须包含时区")
        return value.astimezone(UTC)


@dataclass(frozen=True, kw_only=True)
class RunClaim:
    """固定 bundle、输入与 attempt；run_id 供公开协议，internal_id 只供数据库关联。"""

    run_id: str
    internal_id: int
    attempt: int
    context: ExecutionContext
    bundle: dict[str, Any]
    inputs: dict[str, Any]
    bundle_digest: str
    mode: str = "ONLINE"
    request_trace_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class CompleteRunCommand:
    """引擎输出适配为可持久化 JSON 后提交。"""

    result: dict[str, Any]
    trace: list[dict[str, Any]]
    bundle_digest: str


class GenericRunCommand(BaseModel):
    """内部任务接受契约；新策略执行须有编号，非策略任务及旧回执允许缺失。

    snapshot 固定 Profile 或策略，payload 是业务输入。最终必填由接受服务在
    幂等重读后检查，不能因新增字段让已有回执创建第二次执行。
    deadline_seconds显式None仅用于无总时限Agent；省略仍保留旧的120秒。
    """

    model_config = ConfigDict(extra="forbid")
    kind: Literal["RULE", "AGENT", "SCHEDULE", "REPLAY", "SIMULATION"]
    mode: str = "BACKGROUND"
    request_id: str = Field(min_length=1, max_length=120)
    business_id: BusinessId | None = None
    scenario: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any]
    snapshot: dict[str, Any]
    policy_id: str | None = None
    policy_version: int | None = None
    candidate_change_id: str | None = None
    candidate_revision: int | None = Field(default=None, ge=1)
    deadline_seconds: int | None = Field(default=120, ge=1, le=RunLimits.MAX_DEADLINE_SECONDS)
    max_attempts: int | None = Field(default=None, ge=1, le=20)

    @model_validator(mode="after")
    def require_non_agent_deadline(self) -> "GenericRunCommand":
        """只有Agent明确允许无限；规则、计划与模拟继续要求有限截止时间。"""
        if self.deadline_seconds is None and self.kind != "AGENT":
            raise ValueError("只有Agent运行可以不设置总时限")
        return self


class AgentRecoveryCommand(BaseModel):
    """仅用于持有旧writer死亡证明的内部服务；remaining_seconds=None保留固定无限预算。

    禁止暴露为HTTP/MCP业务入参，调用者必须从原配置及已用预算计算剩余值。"""

    model_config = ConfigDict(extra="forbid")
    run_id: str
    expected_attempt: int = Field(ge=1)
    action: Literal["resume", "terminate"]
    remaining_seconds: float | None = Field(default=0, ge=0, le=RunLimits.MAX_DEADLINE_SECONDS)


@dataclass(frozen=True, kw_only=True)
class ReprocessRunCommand:
    """内部新正式运行；操作 ID 独立幂等，业务编号继承源或显式补充新关联。"""

    source_run_id: str
    operation_id: str
    message_id: str
    use_current_version: bool = False
    business_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class KafkaEvaluationCommand:
    """仅可信接入服务构造的接受参数；Schema来自固定触发器修订，不由消息填写。

    调用者持有消息/分支锁，原文字节不可变；Schema仅在当前短事务内使用。
    """

    policy_id: str
    scenario: str
    trigger_id: str
    trigger_revision: int
    source_schema: dict[str, JsonValue] | None
    raw_value: bytes
    message_max_bytes: int
    origin: RunOrigin
