"""计划输入契约；时间单位秒，时间窗和扫描游标不依赖 Worker 当前时区。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import Field, field_validator, model_validator

from agent_platform.modules.history.report_contracts import HistoryReportReference
from agent_platform.modules.policies.schemas import DataOperation, JsonObject, StrictModel
from agent_platform.modules.runs.business_identity import BusinessId


class TimetableSpec(StrictModel):
    """标准五段 cron；DST 不存在时刻跳过，重复本地时刻只取 fold=0。"""

    schedule_type: Literal["interval", "cron"]
    interval_seconds: int | None = Field(default=None, ge=1, le=31536000)
    cron_expression: str | None = Field(default=None, max_length=120)
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError("timezone 必须是有效 IANA 时区") from error
        return value

    @model_validator(mode="after")
    def valid_schedule(self) -> TimetableSpec:
        if self.schedule_type == "interval":
            if self.interval_seconds is None or self.cron_expression:
                raise ValueError("interval 需要 interval_seconds，不能同时设置 cron")
        elif (
            not self.cron_expression
            or len(self.cron_expression.split()) != 5
            or not croniter.is_valid(self.cron_expression)
            or self.interval_seconds is not None
        ):
            raise ValueError("cron 使用五段 分/时/日/月/周，不能同时设置 interval")
        return self


class ScanCursor(StrictModel):
    """稳定排序游标；source 必须按事件时间和稳定事件 ID 递增返回。"""

    event_time: datetime
    event_id: str = Field(default="", max_length=160)

    @field_validator("event_time")
    @classmethod
    def aware_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("event_time 必须带时区")
        return value.astimezone(UTC)


class ScanSpec(StrictModel):
    """数据源查询显式绑定 cursor_event_time/cursor_event_id/window_end。"""

    connection_id: str
    connection_revision: int = Field(ge=1)
    operation: DataOperation
    initial_cursor: ScanCursor
    batch_size: int = Field(default=100, ge=1, le=1000)
    max_batches: int = Field(default=10, ge=1, le=100)
    source_consistency: Literal["append_only", "watermark"] = "watermark"

    @model_validator(mode="after")
    def completeness_is_explicit(self) -> ScanSpec:
        if self.source_consistency == "watermark" and not self.operation.quality.watermark_path:
            raise ValueError(
                "可迟到数据扫描必须指定完整摄入水位；仅保证严格追加的来源可声明 append_only"
            )
        return self


class ScheduleParameters(StrictModel):
    """固定目标与业务输入；业务编号在启用规则计划时必填，回放可继承来源。

    非策略任务和扫描控制计划不伪造编号；扫描事件各自携带编号。身份不来自参数。
    """

    policy_id: str | None = None
    business_id: BusinessId | None = None
    policy_version: int | None = Field(default=None, ge=1)
    profile_id: str | None = None
    profile_revision: int | None = Field(default=None, ge=1)
    source_run_id: str | None = None
    candidate_change_id: str | None = None
    content: str = Field(
        default="请分析指定窗口内的数据，形成有证据的报告和待人工审核的规则草稿。", max_length=20000
    )
    payload: JsonObject = Field(default_factory=dict)
    window_seconds: int = Field(default=3600, ge=1, le=31536000)
    scan: ScanSpec | None = None


class CreateScheduleCommand(TimetableSpec):
    """创建独立计划；可选幂等键仅用于此次创建，不进入计划定义及后续修订。"""

    idempotency_key: str | None = Field(default=None, min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=160)
    target_kind: Literal["RULE_EVALUATION", "DATA_SCAN", "AGENT_ANALYSIS", "REPLAY"]
    enabled: bool = True
    parameters: ScheduleParameters
    timeout_seconds: int = Field(default=120, ge=1, le=86400)
    max_attempts: int = Field(default=3, ge=1, le=20)
    version_mode: Literal["active", "fixed"] = "active"

    @model_validator(mode="after")
    def target_is_complete(self) -> CreateScheduleCommand:
        if self.target_kind in {"RULE_EVALUATION", "DATA_SCAN"}:
            if not self.parameters.policy_id:
                raise ValueError("规则/扫描计划必须指定 policy_id")
            if self.version_mode == "fixed" and self.parameters.policy_version is None:
                raise ValueError("固定版本计划必须指定 policy_version")
        if self.target_kind == "DATA_SCAN" and self.parameters.scan is None:
            raise ValueError("DATA_SCAN 必须提供 scan 配置")
        if self.target_kind == "AGENT_ANALYSIS":
            if not self.parameters.profile_id:
                raise ValueError("Agent 分析必须指定 profile_id")
            if self.version_mode == "fixed" and self.parameters.profile_revision is None:
                raise ValueError("固定版本分析必须指定 profile_revision")
        if self.target_kind == "REPLAY" and not self.parameters.source_run_id:
            raise ValueError("回放计划必须指定 source_run_id")
        return self


class UpdateScheduleCommand(StrictModel):
    """PATCH 只更新出现的字段，最终合并后重新验证完整定义。"""

    expected_revision: int = Field(ge=1)
    name: str | None = None
    target_kind: Literal["RULE_EVALUATION", "DATA_SCAN", "AGENT_ANALYSIS", "REPLAY"] | None = None
    schedule_type: Literal["interval", "cron"] | None = None
    interval_seconds: int | None = None
    cron_expression: str | None = None
    timezone: str | None = None
    enabled: bool | None = None
    parameters: ScheduleParameters | None = None
    timeout_seconds: int | None = None
    max_attempts: int | None = None
    version_mode: Literal["active", "fixed"] | None = None


class ManualTriggerCommand(StrictModel):
    """手动补跑独立幂等标识；显式时间窗必须完整并带原因。"""

    idempotency_key: str = Field(min_length=1, max_length=120)
    window_start: datetime | None = None
    window_end: datetime | None = None
    reason: str = Field(default="手动执行", min_length=1, max_length=500)

    @model_validator(mode="after")
    def valid_window(self) -> ManualTriggerCommand:
        if (self.window_start is None) != (self.window_end is None):
            raise ValueError("补跑窗口必须同时提供起止时间")
        if self.window_start is not None and self.window_end is not None:
            if (
                self.window_start.tzinfo is None
                or self.window_end.tzinfo is None
                or self.window_start >= self.window_end
            ):
                raise ValueError("窗口必须带时区且起点早于终点")
        return self


class ScheduleReportQuery(StrictModel):
    """指定唯一计划触发，不能由请求指定 run 或执行身份来扩大可见范围。"""

    schedule_id: str
    trigger_id: str


class ScheduleDraftReference(StrictModel):
    """本次分析实际产生的草稿引用；审核人应到普通草稿入口读取当前内容。"""

    id: str
    policy_id: str
    revision: int
    status: str


class ScheduleAnalysisReport(StrictModel):
    """计划管理视图，只投影最终报告及草稿引用，不公开会话或 checkpoint。"""

    schedule_id: str
    trigger_id: str
    schedule_revision: int
    run_id: str
    status: str
    result: JsonObject | None
    error_code: str | None
    drafts: list[ScheduleDraftReference]
    drafts_truncated: bool
    artifacts: list[HistoryReportReference] = Field(default_factory=list)
    artifacts_truncated: bool = False
