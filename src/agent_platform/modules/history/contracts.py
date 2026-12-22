"""历史查询输入与可信范围分离；所有窗口采用 UTC created_at 半开区间。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, Self

from pydantic import ConfigDict, Field, JsonValue, field_validator, model_validator

from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.business_identity import BusinessId


class HistoryLimits:
    """历史工具固定资源上限；不允许模型扩大分页或取证预算。"""

    MAX_WINDOW_DAYS: Final = 31
    DEFAULT_PAGE_SIZE: Final = 30
    MAX_PAGE_SIZE: Final = 100
    MAX_CURSOR_CHARS: Final = 1024
    MAX_TRACE_BYTES: Final = 262144
    MAX_TOOL_CALL_ID_CHARS: Final = 160


class HistoryInterval(StrictModel):
    """可信区间公共值对象；只校验时区与半开区间，不授予查询权限。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    start: datetime
    end: datetime

    @field_validator("start", "end")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        """统一时区但不猜测客户端本地时间。"""
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("历史窗口必须包含时区")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def bounded_interval(self) -> Self:
        """保持查询选择性，避免用户通过极长窗口扫描全部历史。"""
        if not self.start < self.end:
            raise ValueError("历史窗口结束时间必须晚于开始时间")
        return self


class HistoryWindow(HistoryInterval):
    """用户选择窗口上限31天；真实计划可更长，但每次查询仍必须分段。"""

    @model_validator(mode="after")
    def bounded_window(self) -> Self:
        """大计划窗口不扩大单次查询的资源预算。"""
        if self.end - self.start > timedelta(days=HistoryLimits.MAX_WINDOW_DAYS):
            raise ValueError("单次历史窗口不能超过31天")
        return self


@dataclass(frozen=True, kw_only=True)
class HistoryAccessScope:
    """应用层已复核的策略范围及可选计划窗口；禁止从模型入参直接构造。

    空 policy_ids 表示无可访问策略。Agent 调用方仍须每次加载有效身份、
    校验父运行 fencing 和 Profile，再取策略授权与会话上下文的交集。
    """

    policy_ids: frozenset[str]
    window: HistoryInterval | None = None


class HistorySelection(StrictModel):
    """单策略、单种类、显式窗口；不接受租户、权限或可信身份字段。"""

    policy_id: str = Field(min_length=1, max_length=36)
    window: HistoryWindow
    kind: Literal["RULE", "SIMULATION"] = "RULE"


class HistoryListQuery(HistorySelection):
    """有界稳定升序分页；游标只表达位置，不授予访问权限。"""

    limit: int = Field(
        default=HistoryLimits.DEFAULT_PAGE_SIZE, ge=1, le=HistoryLimits.MAX_PAGE_SIZE
    )
    cursor: str | None = Field(default=None, max_length=HistoryLimits.MAX_CURSOR_CHARS)


class HistoryTraceQuery(HistorySelection):
    """同一范围内读取一个源运行；任意 run_id 不能绕过窗口。"""

    run_id: str = Field(min_length=1, max_length=36)


class HistorySample(StrictModel):
    """固定版本摘要；列表不返回业务输入、结果及完整策略包。"""

    run_id: str
    business_id: str | None = None
    policy_id: str
    kind: Literal["RULE", "SIMULATION"]
    status: str
    policy_version: int | None
    candidate_change_id: str | None
    candidate_revision: int | None
    bundle_digest: str
    created_at: datetime
    completed_at: datetime | None


class HistoryPage(StrictModel):
    """分页事实不代表整个总体，has_more 只表示本次多取到一条样本。"""

    selection: HistorySelection
    items: list[HistorySample]
    next_cursor: str | None
    has_more: bool
    time_field: Literal["created_at"] = "created_at"
    ordering: Literal["created_at ASC, id ASC"] = "created_at ASC, id ASC"


class HistoryTrace(StrictModel):
    """固定 trace 原样投影；缺失和裁剪显式标记，不补造成功或零缺失。"""

    sample: HistorySample
    trace: list[dict[str, JsonValue]] | None
    trace_available: bool
    trace_truncated: bool


class HistoryReplayQuery(HistoryTraceQuery):
    """单个历史样本离线复核；指定候选时必须提供精确修订和内容摘要。"""

    candidate_change_id: str | None = Field(default=None, min_length=1, max_length=36)
    business_id: BusinessId | None = None
    expected_candidate_revision: int | None = Field(default=None, ge=1)
    expected_candidate_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def candidate_identity(self) -> Self:
        """拒绝不完整目标，原版回放则三个候选字段都不提供。"""
        fields = (
            self.candidate_change_id,
            self.expected_candidate_revision,
            self.expected_candidate_digest,
        )
        if any(value is not None for value in fields) and any(value is None for value in fields):
            raise ValueError("候选标识、修订与摘要必须同时提供")
        return self
