"""已报告用量和公开读取契约：未知值用 null，预算数不命名为实际计费。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import Field

from agent_platform.modules.agents.usage_models import ModelRequestOutcome
from agent_platform.modules.policies.schemas import JsonObject, StrictModel


@dataclass(frozen=True, kw_only=True)
class ReportedModelUsage:
    """供应商明确返回的成功请求用量；不从字符数或预留反推实际值。"""

    total_tokens: int
    input_tokens: int | None = None
    output_tokens: int | None = None

    def __post_init__(self) -> None:
        for value in (self.total_tokens, self.input_tokens, self.output_tokens):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError("已报告 token 必须为非负整数或未知")


class ModelRequestUsageView(StrictModel):
    """一个预留槽的观测；started_at仅证明预留，不证明请求到达供应商。"""

    call_index: int
    reserved_tokens: int
    reported_input_tokens: int | None
    reported_output_tokens: int | None
    reported_total_tokens: int | None
    settled: bool
    outcome: ModelRequestOutcome
    started_at: datetime
    finished_at: datetime | None


class AgentUsageSummary(StrictModel):
    """覆盖率只评价账本覆盖，不表示所有尝试均有供应商usage或已计费。"""

    model_reservations: int
    tool_reservations: int
    budget_tokens: int
    active_seconds_recorded: float
    wall_seconds: float
    wall_complete: bool
    human_wait_seconds: float | None = None
    human_wait_status: Literal["unknown", "recorded"] = "unknown"
    instrumentation: Literal["physical_requests", "not_instrumented"]
    coverage: Literal["unknown", "partial", "complete"]
    recorded_attempts: int
    reported_attempts: int
    unknown_usage_attempts: int
    reported_input_tokens: int | None
    reported_output_tokens: int | None
    reported_total_tokens: int | None


class HumanWaitInterval(StrictModel):
    """由同一attempt的pause/resume审计配对；展示已记录时间，不推断真实操作时刻。"""

    attempt: int
    started_at: datetime
    finished_at: datetime
    seconds: float
    source: Literal["pause_resume_audit"] = "pause_resume_audit"


class AgentUsageView(AgentUsageSummary):
    """本人运行用量详情，不含输入/结果正文；固定预算来自该run快照。"""

    run_id: str
    fixed_limits: JsonObject
    attempts: list[ModelRequestUsageView]
    attempts_total: int
    attempts_offset: int
    attempts_limit: int
    human_wait_intervals: list[HumanWaitInterval] = Field(default_factory=list)
    notice: str


class AgentRunHistoryItem(StrictModel):
    """元数据与用量摘要；查看输入/结果仍走原 DATA_READ 证据入口。"""

    run_id: str
    thread_id: str
    profile_revision: int
    status: str
    created_at: datetime
    completed_at: datetime | None
    writer_stopped: bool
    usage: AgentUsageSummary


class AgentRunHistoryPage(StrictModel):
    items: list[AgentRunHistoryItem]
    total: int
