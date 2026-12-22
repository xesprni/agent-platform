"""确定性报告用例：事务外投影计算，最终授权事务内不可变保存与回执关联。"""

from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentProfile, AgentRun, AgentThread
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.models import Change
from agent_platform.modules.history.contracts import HistoryAccessScope
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.history.report_contracts import (
    HistoryReportDocument,
    HistoryReportPage,
    HistoryReportReference,
    HistoryReportStatistics,
    ReportLimits,
    ReportQuery,
)
from agent_platform.modules.history.report_projection import ReportFactProjection
from agent_platform.modules.history.report_statistics import ReportStatisticsService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest


@dataclass(frozen=True, kw_only=True)
class ReportSaveCommand:
    """仅应用层可构造：统计由可信投影计算，不是HTTP或模型工具入参。"""

    query: ReportQuery
    request_key: str
    parent_run_id: str | None
    statistics: HistoryReportStatistics


class HistoryReportService:
    """所有写入调用者必须先持有有效授权/fence；本服务不创建或扩大身份。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def calculate(
        self, query: ReportQuery, actor: Actor, scope: HistoryAccessScope
    ) -> HistoryReportStatistics:
        """短生命周期只读Session分批取得窄事实，关闭事务后做确定性计算。"""
        async with self.database.sessions() as session:
            live = await self.live_actor(session, actor)
            pairs = await ReportFactProjection(session).pairs(query, live, scope)
        return ReportStatisticsService().calculate(query, pairs)

    @staticmethod
    async def live_actor(session: AsyncSession, actor: Actor) -> Actor:
        """读取服务同样复核实时身份；旧token/调用者快照不能恢复已撤销权限。"""
        row = await session.scalar(
            select(Identity)
            .where(
                Identity.id == actor.internal_id,
                Identity.tenant_id == actor.tenant_id,
                Identity.enabled.is_(True),
            )
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise DomainError("IDENTITY_REVOKED", "报告读取身份已停用", 403)
        live = Actor(
            id=row.uid,
            internal_id=row.id,
            tenant_id=row.tenant_id,
            username=row.username,
            kind=row.kind,
            permissions=(await AuthorizationReader(session).actor(row)).permissions & actor.permissions,
        )
        live.require(Permission.READ)
        live.require(Permission.DATA_READ)
        return live

    @staticmethod
    async def save(
        session: AsyncSession, command: ReportSaveCommand, actor: Actor
    ) -> HistoryReportDocument:
        """与调用者最终live fence、工具回执及审计同事务；只插入，不更新正文。

        身份行锁序列化同身份跨父运行的请求键竞争；工具键通常已绑定父run/call。
        同键不同请求/父运行拒绝，不能把另一次统计冒充原始不可变报告。
        """
        if not command.request_key or len(command.request_key) > 120:
            raise DomainError("HISTORY_REPORT_INVALID", "报告请求键无效")
        await session.scalar(
            select(Identity.id)
            .where(Identity.id == actor.internal_id, Identity.tenant_id == actor.tenant_id)
            .with_for_update()
        )
        actor = await HistoryReportService.live_actor(session, actor)
        fingerprint = digest(
            {"query": command.query.model_dump(mode="json"), "parent_run_id": command.parent_run_id}
        )
        existing = await session.scalar(
            select(HistoryAnalysisReport).where(
                HistoryAnalysisReport.tenant_id == actor.tenant_id,
                HistoryAnalysisReport.actor_id == actor.internal_id,
                HistoryAnalysisReport.request_key == command.request_key,
            )
        )
        if existing:
            if existing.input_digest != fingerprint:
                raise DomainError(
                    "HISTORY_REPORT_IDEMPOTENCY_CONFLICT", "报告请求键已绑定不同样本", 409
                )
            return await HistoryReportService.document(session, existing)
        value = command.statistics.model_dump(mode="json")
        check_size(value, ReportLimits.MAX_REPORT_BYTES)
        candidate = command.statistics.candidate
        row = HistoryAnalysisReport(
            tenant_id=actor.tenant_id,
            actor_id=actor.internal_id,
            request_key=command.request_key,
            input_digest=fingerprint,
            parent_run_id=await session.scalar(select(Run.id).where(Run.uid == parse_public_uid(command.parent_run_id), Run.tenant_id == actor.tenant_id)) if command.parent_run_id else None,
            policy_id=await session.scalar(select(Policy.id).where(Policy.uid == parse_public_uid(command.query.policy_id), Policy.tenant_id == actor.tenant_id)),
            candidate_change_id=await session.scalar(select(Change.id).where(Change.uid == parse_public_uid(candidate.candidate_change_id), Change.tenant_id == actor.tenant_id)) if candidate and candidate.candidate_change_id else None,
            candidate_revision=candidate.candidate_revision if candidate else None,
            candidate_digest=candidate.bundle_digest if candidate else None,
            report_digest=digest(value),
            statistics=value,
        )
        session.add(row)
        await session.flush()
        record_audit(
            session,
            actor,
            AuditEvent(
                action="history.report.created",
                resource_id=row.uid,
                payload={
                    "parent_run_id": command.parent_run_id,
                    "report_digest": row.report_digest,
                    "sample_count": command.statistics.sample_count,
                },
            ),
        )
        return await HistoryReportService.document(session, row)

    @staticmethod
    async def document(session: AsyncSession, row: HistoryAnalysisReport) -> HistoryReportDocument:
        """读取时校验已持久正文；损坏或协议不明不能返回空成功。"""
        try:
            statistics = HistoryReportStatistics.model_validate(row.statistics)
        except ValidationError as error:
            raise DomainError("HISTORY_REPORT_CORRUPT", "报告正文不符合固定协议", 409) from error
        if digest(statistics.model_dump(mode="json")) != row.report_digest:
            raise DomainError("HISTORY_REPORT_CORRUPT", "报告摘要与持久正文不一致", 409)
        return HistoryReportDocument(
            id=row.uid,
            report_digest=row.report_digest,
            created_at=aware(row.created_at),
            parent_run_id=await session.scalar(select(Run.uid).where(Run.id == row.parent_run_id)) if row.parent_run_id is not None else None,
            statistics=statistics,
        )

    @staticmethod
    async def parent_access(
        session: AsyncSession, parent_run_id: int, owner_id: int, actor: Actor
    ) -> None:
        """只查父关联与当前Profile，不公开会话；不要求已结束父运行仍持有fence。"""
        profile_id = await session.scalar(
            select(AgentThread.profile_id)
            .join(AgentProfile, AgentProfile.id == AgentThread.profile_id)
            .join(AgentRun, AgentRun.thread_id == AgentThread.id)
            .join(Run, Run.id == AgentRun.run_id)
            .where(
                Run.id == parent_run_id,
                Run.tenant_id == actor.tenant_id,
                Run.actor_id == owner_id,
                Run.kind == "AGENT",
                AgentThread.tenant_id == actor.tenant_id,
                AgentThread.actor_id == owner_id,
                func.lower(func.hex(AgentProfile.uid)) == func.replace(Run.bundle["profile_id"].as_string(), "-", ""),
            )
        )
        if profile_id is None:
            raise DomainError("HISTORY_REPORT_NOT_FOUND", "报告父运行关联不可用", 404)
        profile = await AgentProfileAccess.require_by_id(session, profile_id, actor)
        if not profile.enabled:
            raise DomainError("AGENT_DISABLED", "报告关联Agent已停用", 403)

    async def read(self, report_id: str, actor: Actor) -> HistoryReportDocument:
        """普通入口仅当前本人报告；父Profile改为私有或停用后拒绝读取。"""
        async with self.database.sessions.begin() as session:
            live = await self.live_actor(session, actor)
            row = await session.scalar(
                select(HistoryAnalysisReport).where(
                    HistoryAnalysisReport.uid == parse_public_uid(report_id),
                    HistoryAnalysisReport.tenant_id == live.tenant_id,
                    HistoryAnalysisReport.actor_id == live.internal_id,
                )
            )
            if row is None:
                raise DomainError("HISTORY_REPORT_NOT_FOUND", "报告不存在", 404)
            if row.parent_run_id:
                await self.parent_access(session, row.parent_run_id, row.actor_id, live)
            record_audit(
                session,
                live,
                AuditEvent(
                    action="history.report.read",
                    resource_id=row.uid,
                    payload={"report_digest": row.report_digest},
                ),
            )
            return await self.document(session, row)

    async def list_for_run(self, run_id: str, actor: Actor) -> HistoryReportPage:
        """只投影本人真实Agent运行的摘要，正文走独立授权读取。"""
        async with self.database.sessions.begin() as session:
            live = await self.live_actor(session, actor)
            parent_id = await session.scalar(select(Run.id).where(Run.uid == parse_public_uid(run_id), Run.tenant_id == live.tenant_id, Run.actor_id == live.internal_id))
            if parent_id is None:
                raise DomainError("HISTORY_REPORT_NOT_FOUND", "报告父运行不存在", 404)
            await self.parent_access(session, parent_id, live.internal_id, live)
            items, truncated = await self.references(session, parent_id, live.internal_id, live)
            record_audit(
                session,
                live,
                AuditEvent(
                    action="history.report.list",
                    resource_id=run_id,
                    payload={"count": len(items), "truncated": truncated},
                ),
            )
            return HistoryReportPage(items=items, truncated=truncated)

    @staticmethod
    async def schedule_parent(
        session: AsyncSession, schedule_id: str, trigger_id: str, actor: Actor
    ) -> tuple[int, int]:
        """计划管理读取走唯一真实Trigger关联，不能任意填写run或使用私有thread旁路。"""
        actor.require(Permission.EDIT)
        row = (
            await session.execute(
                select(Run.id, Run.actor_id)
                .join(ScheduleTrigger, ScheduleTrigger.run_id == Run.id)
                .join(Schedule, Schedule.id == ScheduleTrigger.schedule_id)
                .where(
                    Schedule.uid == parse_public_uid(schedule_id),
                    Schedule.tenant_id == actor.tenant_id,
                    ScheduleTrigger.uid == parse_public_uid(trigger_id),
                    ScheduleTrigger.status == "ACCEPTED",
                    ScheduleTrigger.revision > 0,
                    ScheduleTrigger.revision <= Schedule.revision,
                    Run.tenant_id == actor.tenant_id,
                    Run.actor_id == Schedule.service_identity_id,
                    Run.kind == "AGENT",
                    Run.mode == "ANALYSIS",
                )
            )
        ).one_or_none()
        if row is None:
            raise DomainError("SCHEDULE_REPORT_NOT_FOUND", "计划分析产物关联不存在", 404)
        await HistoryReportService.parent_access(session, row.id, row.actor_id, actor)
        return row.id, row.actor_id

    @staticmethod
    async def references(
        session: AsyncSession, parent_run_id: int, owner_id: int, actor: Actor
    ) -> tuple[list[HistoryReportReference], bool]:
        """计划列表只投影摘要字段，最多10个；不加载任何statistics正文。"""
        rows = (
            await session.execute(
                select(
                    HistoryAnalysisReport.uid.label("id"),
                    HistoryAnalysisReport.report_digest,
                    HistoryAnalysisReport.created_at,
                    Policy.uid.label("policy_id"),
                    HistoryAnalysisReport.statistics["sample_count"]
                    .as_integer()
                    .label("sample_count"),
                    HistoryAnalysisReport.statistics["comparison_mode"]
                    .as_string()
                    .label("comparison_mode"),
                )
                .join(Policy, Policy.id == HistoryAnalysisReport.policy_id)
                .where(
                    HistoryAnalysisReport.tenant_id == actor.tenant_id,
                    HistoryAnalysisReport.actor_id == owner_id,
                    HistoryAnalysisReport.parent_run_id == parent_run_id,
                )
                .order_by(HistoryAnalysisReport.created_at, HistoryAnalysisReport.id)
                .limit(ReportLimits.MAX_ARTIFACTS + 1)
            )
        ).all()
        values = [
            HistoryReportReference.model_validate(
                {**dict(row._mapping), "created_at": aware(row.created_at)}
            )
            for row in rows[: ReportLimits.MAX_ARTIFACTS]
        ]
        check_size(
            [value.model_dump(mode="json") for value in values], ReportLimits.MAX_ARTIFACT_BYTES
        )
        return values, len(rows) > ReportLimits.MAX_ARTIFACTS

    async def read_schedule(
        self, schedule_id: str, trigger_id: str, report_id: str, actor: Actor
    ) -> HistoryReportDocument:
        """计划管理员可读真正关联的服务身份产物；不放宽普通报告或会话可见性。"""
        async with self.database.sessions.begin() as session:
            live = await self.live_actor(session, actor)
            parent_id, owner_id = await self.schedule_parent(session, schedule_id, trigger_id, live)
            row = await session.scalar(
                select(HistoryAnalysisReport).where(
                    HistoryAnalysisReport.uid == parse_public_uid(report_id),
                    HistoryAnalysisReport.tenant_id == live.tenant_id,
                    HistoryAnalysisReport.actor_id == owner_id,
                    HistoryAnalysisReport.parent_run_id == parent_id,
                )
            )
            if row is None:
                raise DomainError("HISTORY_REPORT_NOT_FOUND", "计划关联报告不存在", 404)
            record_audit(
                session,
                live,
                AuditEvent(
                    action="schedule.artifact.read",
                    resource_id=row.uid,
                    payload={"schedule_id": schedule_id, "trigger_id": trigger_id},
                ),
            )
            return await self.document(session, row)
