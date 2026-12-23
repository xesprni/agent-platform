"""本人 Agent 运行与用量投影：单页批量读账本，不解析事件猜实际用量或等待时长。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from pydantic import TypeAdapter
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.database import aware, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.management_schemas import AgentRunHistoryQuery, AgentUsageQuery
from agent_platform.modules.agents.models import AgentRun, AgentThread
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.usage_contracts import (
    AgentRunHistoryItem,
    AgentRunHistoryPage,
    AgentUsageSummary,
    AgentUsageView,
    ModelRequestUsageView,
)
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage, ModelRequestOutcome
from agent_platform.modules.agents.wait_usage import AgentWaitUsage
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class ModelUsageAggregate:
    """完整账本的固定大小聚合；联合主键唯一性使count/min/max可证明序号无缺口。"""

    run_id: int
    recorded_attempts: int = 0
    first_call_index: int | None = None
    last_call_index: int | None = None
    reported_attempts: int = 0
    input_reported_attempts: int = 0
    output_reported_attempts: int = 0
    reported_total_tokens: int | None = None
    reported_input_tokens: int | None = None
    reported_output_tokens: int | None = None

    def coverage(self, model_calls: int) -> Literal["unknown", "complete", "partial"]:
        """没有账本为未知；只在恰好覆盖1..model_calls时标记完整。"""
        if self.recorded_attempts == 0:
            return "unknown"
        if (
            self.recorded_attempts == model_calls
            and self.first_call_index == 1
            and self.last_call_index == model_calls
        ):
            return "complete"
        return "partial"


class AgentUsageService:
    """READ只返回元数据/计数；本人tenant+live Profile过滤与RunService一致。"""

    NOTICE: Final = (
        "预算token包含未知请求的预留，不是实际计费。账本完整不代表供应商usage完整；"
        "RESERVED不证明已发送。人工等待只显示完整pause/resume审计区间；证据不足为未知，不以墙钟减活动推算。"
    )

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def summary(
        run: Run,
        extension: AgentRun,
        aggregate: ModelUsageAggregate,
        version: int,
        now: datetime,
    ) -> AgentUsageSummary:
        """只汇总明确报告的值；输入/输出部分缺失时各自为null，不用0补齐。"""
        instrumented = version >= 3
        return AgentUsageSummary(
            model_reservations=extension.model_calls,
            tool_reservations=extension.tool_calls,
            budget_tokens=extension.tokens_reserved,
            active_seconds_recorded=extension.execution_seconds,
            wall_seconds=max(0, ((run.completed_at or now) - run.created_at).total_seconds()),
            wall_complete=run.completed_at is not None,
            instrumentation="physical_requests" if instrumented else "not_instrumented",
            coverage=aggregate.coverage(extension.model_calls),
            recorded_attempts=aggregate.recorded_attempts,
            reported_attempts=aggregate.reported_attempts,
            unknown_usage_attempts=max(0, extension.model_calls - aggregate.reported_attempts),
            reported_total_tokens=aggregate.reported_total_tokens,
            reported_input_tokens=aggregate.reported_input_tokens
            if aggregate.reported_attempts
            and aggregate.input_reported_attempts == aggregate.reported_attempts
            else None,
            reported_output_tokens=aggregate.reported_output_tokens
            if aggregate.reported_attempts
            and aggregate.output_reported_attempts == aggregate.reported_attempts
            else None,
        )

    async def _aggregates(self, identifiers: list[int]) -> dict[int, ModelUsageAggregate]:
        """仅接收已授权run键；数据库全账本分组，每页最多返回100个聚合，不加载明细。"""
        if not identifiers:
            return {}
        usage = AgentModelRequestUsage
        known = usage.reported_total_tokens.is_not(None)
        rows = await self.session.execute(
            select(
                usage.run_id.label("run_id"),
                func.count(usage.call_index).label("recorded_attempts"),
                func.min(usage.call_index).label("first_call_index"),
                func.max(usage.call_index).label("last_call_index"),
                func.count(usage.reported_total_tokens).label("reported_attempts"),
                func.count(case((known, usage.reported_input_tokens))).label("input_reported_attempts"),
                func.count(case((known, usage.reported_output_tokens))).label("output_reported_attempts"),
                func.sum(usage.reported_total_tokens).label("reported_total_tokens"),
                func.sum(case((known, usage.reported_input_tokens))).label("reported_input_tokens"),
                func.sum(case((known, usage.reported_output_tokens))).label("reported_output_tokens"),
            )
            .where(usage.run_id.in_(identifiers))
            .group_by(usage.run_id)
        )
        adapter = TypeAdapter(ModelUsageAggregate)
        aggregates = [adapter.validate_python(dict(row._mapping)) for row in rows]
        return {aggregate.run_id: aggregate for aggregate in aggregates}

    async def read(
        self, run_id: str, actor: Actor, *, query: AgentUsageQuery | None = None
    ) -> AgentUsageView:
        """只读本人运行：全账本摘要与明细页分离，缺省保留首100条兼容调用。"""
        actor.require(Permission.READ)
        page = query or AgentUsageQuery()
        marker_field = Run.bundle["config"]["schema_version"]
        budget_field = Run.bundle["config"]["memory"]["context_token_budget"]
        found = (
            await self.session.execute(
                select(
                    Run,
                    AgentRun,
                    case((func.json_type(marker_field) == "INTEGER", marker_field.as_integer())),
                    Run.bundle["config"]["execution"],
                    case((func.json_type(budget_field) == "INTEGER", budget_field.as_integer())),
                )
                .join(AgentRun, AgentRun.run_id == Run.id)
                .options(
                    load_only(
                        Run.id,
                        Run.uid,
                        Run.created_at,
                        Run.completed_at,
                        Run.attempt,
                        raiseload=True,
                    ),
                    load_only(
                        AgentRun.model_calls,
                        AgentRun.tool_calls,
                        AgentRun.tokens_reserved,
                        AgentRun.execution_seconds,
                        raiseload=True,
                    ),
                )
                .where(
                    Run.uid == parse_public_uid(run_id),
                    Run.kind == "AGENT",
                    RunService.visible_condition(actor, allow_unbound_legacy=False),
                )
            )
        ).one_or_none()
        if found is None:
            raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
        run, extension, marker, execution, context_budget = found
        # 历史缺配置只能呈现未知额度，不能用执行Loader或新默认值重建事实。
        version = marker if isinstance(marker, int) and not isinstance(marker, bool) else 1
        limits: dict[str, int] = {}
        if isinstance(execution, dict):
            for key in ("max_model_calls", "max_tool_calls", "max_tokens", "timeout_seconds"):
                value = execution.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    limits[key] = value
        if isinstance(context_budget, int) and not isinstance(context_budget, bool):
            limits["context_token_budget"] = context_budget
        aggregate = (await self._aggregates([run.id])).get(run.id, ModelUsageAggregate(run_id=run.id))
        entries = list(await self.session.scalars(
            select(AgentModelRequestUsage)
            .where(AgentModelRequestUsage.run_id == run.id)
            .order_by(AgentModelRequestUsage.call_index)
            .offset(page.offset).limit(page.limit)
        ))
        now = await database_now(self.session)
        summary = self.summary(run, extension, aggregate, version, now)
        waiting = await AgentWaitUsage.read(
            self.session,
            run_id=run_id,
            tenant_id=actor.tenant_id,
            attempt_count=run.attempt,
            end=run.completed_at or now,
        )
        summary.human_wait_seconds = waiting.seconds
        summary.human_wait_status = "recorded" if waiting.seconds is not None else "unknown"
        return AgentUsageView(
            **summary.model_dump(),
            human_wait_intervals=list(waiting.intervals),
            run_id=run_id,
            fixed_limits=limits,
            attempts_total=aggregate.recorded_attempts,
            attempts_offset=page.offset,
            attempts_limit=page.limit,
            attempts=[
                ModelRequestUsageView(
                    call_index=item.call_index,
                    reserved_tokens=item.reserved_tokens,
                    reported_input_tokens=item.reported_input_tokens,
                    reported_output_tokens=item.reported_output_tokens,
                    reported_total_tokens=item.reported_total_tokens,
                    settled=item.settled,
                    outcome=ModelRequestOutcome(item.outcome),
                    started_at=aware(item.started_at),
                    finished_at=aware(item.finished_at) if item.finished_at else None,
                )
                for item in entries
            ],
            notice=self.NOTICE,
        )

    async def history(
        self, profile_id: str, query: AgentRunHistoryQuery, actor: Actor
    ) -> AgentRunHistoryPage:
        """count和页面同过滤，created_at/id稳定排序；不含输入/结果/事件内容。"""
        profile = await AgentProfileAccess.require(self.session, profile_id, actor)
        predicate = [
            Run.kind == "AGENT",
            AgentThread.profile_id == profile.id,
            RunService.visible_condition(actor, allow_unbound_legacy=False),
        ]
        if query.status is not None:
            predicate.append(Run.status == query.status)
        if query.profile_revision is not None:
            predicate.append(AgentRun.profile_revision == query.profile_revision)
        base = (
            select(Run.id)
            .join(AgentRun, AgentRun.run_id == Run.id)
            .join(AgentThread, AgentThread.id == AgentRun.thread_id)
            .where(*predicate)
        )
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        rows = (
            await self.session.execute(
                select(Run, AgentRun, Run.bundle["config"]["schema_version"].as_integer(), AgentThread.uid)
                .join(AgentRun, AgentRun.run_id == Run.id)
                .join(AgentThread, AgentThread.id == AgentRun.thread_id)
                .where(*predicate)
                .options(
                    load_only(Run.id, Run.uid, Run.status, Run.created_at, Run.completed_at, raiseload=True),
                    load_only(
                        AgentRun.thread_id,
                        AgentRun.profile_revision,
                        AgentRun.writer_stopped,
                        AgentRun.model_calls,
                        AgentRun.tool_calls,
                        AgentRun.tokens_reserved,
                        AgentRun.execution_seconds,
                        raiseload=True,
                    ),
                )
                .order_by(Run.created_at.desc(), Run.id.desc())
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        aggregates = await self._aggregates([run.id for run, _, _, _ in rows])
        now = await database_now(self.session)
        return AgentRunHistoryPage(
            total=total or 0,
            items=[
                AgentRunHistoryItem(
                    run_id=run.uid,
                    thread_id=thread_uid,
                    profile_revision=extension.profile_revision,
                    status=run.status,
                    created_at=aware(run.created_at),
                    completed_at=aware(run.completed_at) if run.completed_at else None,
                    writer_stopped=extension.writer_stopped,
                    usage=self.summary(
                        run, extension, aggregates.get(run.id, ModelUsageAggregate(run_id=run.id)),
                        version or 1, now,
                    ),
                )
                for run, extension, version, thread_uid in rows
            ],
        )
