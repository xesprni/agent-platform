"""计划 CRUD、逻辑去重与固定目标接受；所有平台 MySQL 访问通过 ORM。"""

from __future__ import annotations

from builtins import list as list_type
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.models import Change, ChangeOrigin
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.history.reports import HistoryReportService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.modules.runs.business_identity import require_business_id, resolve_business_id
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.runs.schemas import GenericRunCommand, RunOrigin, RunSourceKind
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.clock import ScheduleClock, ScheduleLimits
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    ScheduleAnalysisReport,
    ScheduleDraftReference,
    ScheduleReportQuery,
    UpdateScheduleCommand,
)
from agent_platform.modules.schedules.transactions import ScheduleTransactionRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


@dataclass(frozen=True, kw_only=True)
class TriggerRequest:
    """定时/手动入口共用的逻辑窗口与去重信息，不承载可伪造执行身份。"""

    key: str
    fingerprint: str
    logical_time: datetime | None
    window_start: datetime
    window_end: datetime
    details: JsonObject = field(default_factory=dict)


class ScheduleService:
    """行锁提供单计划占用保护；tick 事务不等待任何网络、Redis 或模型调用。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings
        self.clock = ScheduleClock()
        self.runs = RunService(database, settings)
        self.transactions = ScheduleTransactionRunner(database, settings)

    @staticmethod
    async def get_row(
        session: AsyncSession, schedule_id: str, actor: Actor, *, lock: bool = False
    ) -> Schedule:
        """资源按 tenant 定位，跨租户统一不存在。"""
        actor.require(Permission.READ)
        query = select(Schedule).where(
            Schedule.uid == parse_public_uid(schedule_id), Schedule.tenant_id == actor.tenant_id
        )
        row = await session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise DomainError("SCHEDULE_NOT_FOUND", "计划不存在", 404)
        return row

    @staticmethod
    async def service_actor(session: AsyncSession, row: Schedule) -> Actor:
        """每次触发重读服务身份；撤权后不能沿用创建者会话或历史权限。"""
        identity = await session.scalar(
            select(Identity).where(
                Identity.id == row.service_identity_id,
                Identity.tenant_id == row.tenant_id,
                Identity.kind == "service",
                Identity.enabled.is_(True),
            )
        )
        if identity is None:
            raise DomainError("SCHEDULE_IDENTITY_DISABLED", "计划服务身份不可用", 403)
        current = await AuthorizationReader(session).actor(identity)
        actor = current.model_copy(update={"permissions": current.permissions - {
            Permission.REVIEW, Permission.PUBLISH, Permission.IDENTITY_MANAGE}})
        actor.require(Permission.EXECUTE)
        return actor

    async def create(self, command: CreateScheduleCommand, actor: Actor) -> JsonObject:
        """同租户和创建者可用原键重读计划；同键异参冲突，无键沿用独立创建语义。"""
        actor.require(Permission.EDIT)
        actor.require(Permission.EXECUTE)
        definition = command.model_dump(mode="json", exclude={"idempotency_key"})
        check_size(definition, self.settings.payload_max_bytes)
        key_digest = (
            digest([actor.id, command.idempotency_key]) if command.idempotency_key else None
        )
        input_digest = digest(definition) if key_digest else None

        async def previous(session: AsyncSession) -> JsonObject | None:
            row = await session.scalar(
                select(Schedule).where(
                    Schedule.tenant_id == actor.tenant_id,
                    Schedule.creation_key_digest == key_digest,
                )
            )
            if row is None:
                return None
            if row.creation_input_digest != input_digest:
                raise DomainError("IDEMPOTENCY_CONFLICT", "创建标识已绑定不同计划参数", 409)
            return (await self.describe_many(session, [row]))[0]

        async def transaction(session: AsyncSession) -> JsonObject:
            if key_digest:
                existing = await previous(session)
                if existing is not None:
                    return existing
            now = await database_now(session)
            identifier = new_id()
            identity = Identity(
                uid=new_id(),
                tenant_id=actor.tenant_id,
                username=f"schedule-{identifier}",
                kind="service",
                permissions=sorted(
                    actor.permissions
                    & {Permission.READ, Permission.EDIT, Permission.EXECUTE, Permission.DATA_READ}
                ),
                enabled=True,
            )
            session.add(identity)
            await session.flush()
            row = Schedule(
                uid=identifier,
                tenant_id=actor.tenant_id,
                creation_key_digest=key_digest,
                creation_input_digest=input_digest,
                name=command.name,
                definition=definition,
                enabled=command.enabled,
                revision=1,
                service_identity_id=identity.id,
                next_run_at=self.clock.next(command, now).replace(tzinfo=None),
                effective_at=now,
                scan_cursor=command.parameters.scan.initial_cursor.model_dump(mode="json")
                if command.parameters.scan
                else None,
            )
            session.add(row)
            await session.flush()
            await self._validate_target(session, command, actor)
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="schedule.create",
                    resource_id=row.uid,
                    payload={"revision": row.revision, "service_identity_id": identity.uid},
                ),
            )
            return (await self.describe_many(session, [row]))[0]

        try:
            return await self.transactions.run(transaction)
        except IntegrityError:
            # 并发首次提交由唯一键裁决。失败事务连同服务身份回滚后再读取胜方。
            if key_digest:
                async with self.database.sessions() as session:
                    existing = await previous(session)
                    if existing is not None:
                        return existing
            raise

    async def update(
        self, schedule_id: str, command: UpdateScheduleCommand, actor: Actor
    ) -> JsonObject:
        """CAS 修改影响未来触发；扫描配置改变时要求旧扫描已结束，游标保留不倒退。"""
        actor.require(Permission.EDIT)

        async def transaction(session: AsyncSession) -> JsonObject:
            row = await self.get_row(session, schedule_id, actor, lock=True)
            if row.revision != command.expected_revision:
                raise DomainError("REVISION_CONFLICT", "计划已被修改，请刷新后重试", 409)
            patch = command.model_dump(
                mode="json", exclude_unset=True, exclude={"expected_revision"}
            )
            try:
                definition = CreateScheduleCommand.model_validate({**row.definition, **patch})
            except ValidationError as error:
                raise DomainError("INVALID_SCHEDULE", "计划合并后的配置不完整") from error
            previous = CreateScheduleCommand.model_validate(row.definition)
            if previous.parameters.scan != definition.parameters.scan and await self._occupied(
                session, row
            ):
                raise DomainError("SCHEDULE_BUSY", "扫描仍在运行，不能修改扫描数据口径", 409)
            await self._validate_target(session, definition, actor)
            now = await database_now(session)
            row.definition, row.name, row.enabled = (
                definition.model_dump(mode="json", exclude={"idempotency_key"}),
                definition.name,
                definition.enabled,
            )
            row.revision += 1
            row.effective_at = now
            row.next_run_at = self.clock.next(definition, now).replace(tzinfo=None)
            if row.scan_cursor is None and definition.parameters.scan:
                row.scan_cursor = definition.parameters.scan.initial_cursor.model_dump(mode="json")
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="schedule.update", resource_id=row.uid, payload={"revision": row.revision}
                ),
            )
            return (await self.describe_many(session, [row]))[0]

        return await self.transactions.run(transaction)

    async def set_enabled(self, schedule_id: str, enabled: bool, actor: Actor) -> JsonObject:
        """暂停不取消既有run；恢复先以当前服务身份重验目标，不自动重演暂停区间。"""
        actor.require(Permission.EDIT)

        async def transaction(session: AsyncSession) -> JsonObject:
            row = await self.get_row(session, schedule_id, actor, lock=True)
            if enabled:
                execution_actor = await self.service_actor(session, row)
                await self._validate_target(
                    session,
                    CreateScheduleCommand.model_validate({**row.definition, "enabled": True}),
                    execution_actor,
                )
            if row.enabled != enabled:
                row.enabled = enabled
                row.definition = {**row.definition, "enabled": enabled}
                row.revision += 1
                row.effective_at = await database_now(session)
                if enabled:
                    row.next_run_at = self.clock.next(
                        CreateScheduleCommand.model_validate(row.definition), row.effective_at
                    ).replace(tzinfo=None)
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="schedule.resume" if enabled else "schedule.pause",
                        resource_id=row.uid,
                        payload={"revision": row.revision},
                    ),
                )
            return (await self.describe_many(session, [row]))[0]

        return await self.transactions.run(transaction)

    async def list(self, actor: Actor, offset: int = 0, limit: int = 30) -> JsonObject:
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            total = await session.scalar(
                select(func.count())
                .select_from(Schedule)
                .where(Schedule.tenant_id == actor.tenant_id)
            )
            rows = (
                await session.scalars(
                    select(Schedule)
                    .where(Schedule.tenant_id == actor.tenant_id)
                    .order_by(Schedule.created_at.desc(), Schedule.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return JSON_OBJECT_ADAPTER.validate_python({"items": await self.describe_many(session, list(rows)), "total": total or 0})

    async def get(self, schedule_id: str, actor: Actor) -> JsonObject:
        async with self.database.sessions() as session:
            return (await self.describe_many(session, [await self.get_row(session, schedule_id, actor)]))[0]

    async def history(
        self, schedule_id: str, actor: Actor, offset: int = 0, limit: int = 30
    ) -> JsonObject:
        async with self.database.sessions() as session:
            schedule = await self.get_row(session, schedule_id, actor)
            total = await session.scalar(
                select(func.count())
                .select_from(ScheduleTrigger)
                .where(ScheduleTrigger.schedule_id == schedule.id)
            )
            rows = (
                await session.scalars(
                    select(ScheduleTrigger)
                    .where(ScheduleTrigger.schedule_id == schedule.id)
                    .order_by(ScheduleTrigger.created_at.desc(), ScheduleTrigger.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            ).all()
            return JSON_OBJECT_ADAPTER.validate_python({"items": await self.describe_triggers(session, list(rows)), "total": total or 0})

    async def report(self, query: ScheduleReportQuery, actor: Actor) -> ScheduleAnalysisReport:
        """审计读取单次分析报告；read/edit/data.read 缺一不可。

        此受限投影不改变通用 Run 与会话的所有权。固定触发与服务身份的关联
        必须匹配，即使计划随后改成其他目标，仍可读取旧分析报告。不存在关联
        或非分析运行统一返回 404；失败详情仅公开错误码，避免泄露输入或凭据。
        草稿按服务端回执关联并再次核验创建者和来源，有界批量读取避免 N+1。
        """
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        actor.require(Permission.DATA_READ)

        async def transaction(session: AsyncSession) -> ScheduleAnalysisReport:
            row = (
                await session.execute(
                    select(
                        Schedule.service_identity_id,
                        ScheduleTrigger.revision,
                        Run.id,
                        Run.uid,
                        Run.status,
                        Run.result,
                        Run.error,
                    )
                    .join(ScheduleTrigger, ScheduleTrigger.schedule_id == Schedule.id)
                    .join(Run, Run.id == ScheduleTrigger.run_id)
                    .where(
                        Schedule.uid == parse_public_uid(query.schedule_id),
                        Schedule.tenant_id == actor.tenant_id,
                        ScheduleTrigger.uid == parse_public_uid(query.trigger_id),
                        Run.tenant_id == actor.tenant_id,
                        Run.actor_id == Schedule.service_identity_id,
                        Run.kind == "AGENT",
                        Run.mode == "ANALYSIS",
                    )
                )
            ).one_or_none()
            if row is None:
                raise DomainError("SCHEDULE_REPORT_NOT_FOUND", "计划分析报告不存在", 404)
            references = (
                await session.execute(
                    select(Change.uid.label("id"), Policy.uid.label("policy_id"), Change.revision, Change.status)
                    .join(Policy, Policy.id == Change.policy_id)
                    .where(
                        Change.tenant_id == actor.tenant_id,
                        Change.created_by == row.service_identity_id,
                        Change.origin == ChangeOrigin.AGENT_SCHEDULE,
                        select(AgentToolReceipt.id)
                        .where(
                            AgentToolReceipt.run_id == row.id,
                            func.replace(AgentToolReceipt.result["id"].as_string(), "-", "") == func.lower(func.hex(Change.uid)),
                        )
                        .exists(),
                    )
                    .order_by(Change.created_at, Change.id)
                    .limit(ScheduleLimits.REPORT_DRAFTS + 1)
                )
            ).all()
            # 老计划报告保留；只有存在产物时才额外核对其真实父Profile边界。
            artifacts, artifacts_truncated = await HistoryReportService.references(
                session, row.id, row.service_identity_id, actor
            )
            if artifacts:
                live = await HistoryReportService.live_actor(session, actor)
                await HistoryReportService.schedule_parent(
                    session, query.schedule_id, query.trigger_id, live
                )
            result = ScheduleAnalysisReport(
                schedule_id=query.schedule_id,
                trigger_id=query.trigger_id,
                schedule_revision=row.revision,
                run_id=row.uid,
                status=row.status,
                result=row.result,
                error_code=str(row.error.get("code"))
                if row.error and row.error.get("code")
                else None,
                drafts=[
                    ScheduleDraftReference(
                        id=reference.id,
                        policy_id=reference.policy_id,
                        revision=reference.revision,
                        status=reference.status,
                    )
                    for reference in references[: ScheduleLimits.REPORT_DRAFTS]
                ],
                drafts_truncated=len(references) > ScheduleLimits.REPORT_DRAFTS,
                artifacts=artifacts,
                artifacts_truncated=artifacts_truncated,
            )
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="schedule.report.read",
                    resource_id=query.schedule_id,
                    payload={"trigger_id": query.trigger_id, "run_id": row.uid},
                ),
            )
            return result

        return await self.transactions.run(transaction)

    async def trigger(
        self, schedule_id: str, command: ManualTriggerCommand, actor: Actor
    ) -> JsonObject:
        """手动触发有独立幂等键与窗口；同键不同参数产生冲突。"""
        actor.require(Permission.EXECUTE)

        async def transaction(session: AsyncSession) -> JsonObject:
            row = await self.get_row(session, schedule_id, actor, lock=True)
            key = "manual:" + digest(command.idempotency_key)
            fingerprint = digest(command.model_dump(mode="json"))
            existing = await session.scalar(
                select(ScheduleTrigger).where(
                    ScheduleTrigger.schedule_id == row.id, ScheduleTrigger.trigger_key == key
                )
            )
            if existing:
                if existing.input_digest != fingerprint:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "补跑标识已绑定其他窗口", 409)
                return (await self.describe_triggers(session, [existing]))[0]
            spec = CreateScheduleCommand.model_validate(row.definition)
            end = command.window_end or aware(await database_now(session))
            start = command.window_start or end - timedelta(seconds=spec.parameters.window_seconds)
            trigger = await self._accept(
                session,
                row,
                TriggerRequest(
                    key=key,
                    fingerprint=fingerprint,
                    logical_time=None,
                    window_start=start,
                    window_end=end,
                    details={"reason": command.reason, "requested_by": actor.id},
                ),
            )
            return (await self.describe_triggers(session, [trigger]))[0]

        return await self.transactions.run(transaction)

    async def tick(self, limit: int = ScheduleLimits.TICK_BATCH) -> int:
        """每个计划独立短事务重试；SKIP LOCKED 分担扫描，已提交计划不重复执行。"""
        count = 0
        for _ in range(min(limit, ScheduleLimits.TICK_BATCH)):
            if not await self.transactions.run(self._tick_once):
                break
            count += 1
        return count

    async def _tick_once(self, session: AsyncSession) -> bool:
        """单轮扫描/接受/游标前进同事务，不包含外部 I/O。"""
        now = await database_now(session)
        row = await session.scalar(
            select(Schedule)
            .where(
                Schedule.enabled.is_(True),
                Schedule.next_run_at <= now,
                Schedule.effective_at <= now,
            )
            .order_by(Schedule.next_run_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return False
        spec = CreateScheduleCommand.model_validate(row.definition)
        window = self.clock.due(spec, row.next_run_at, now)
        if window.skipped_from is not None:
            session.add(
                ScheduleTrigger(
                    schedule_id=row.id,
                    revision=row.revision,
                    trigger_key=f"misfire:{window.skipped_from.isoformat()}",
                    input_digest=digest(
                        {
                            "from": window.skipped_from.isoformat(),
                            "to": window.skipped_to.isoformat() if window.skipped_to else None,
                        }
                    ),
                    scheduled_for=window.skipped_from.replace(tzinfo=None),
                    window_start=window.skipped_from.replace(tzinfo=None),
                    window_end=(window.skipped_to or window.skipped_from).replace(tzinfo=None),
                    status="SKIPPED_MISFIRE",
                    details={
                        "skipped_count": window.skipped_count,
                        "count_status": "EXACT"
                        if window.skipped_count is not None
                        else "BOUNDED_RANGE",
                    },
                )
            )
        logical = window.scheduled_for
        await self._accept(
            session,
            row,
            TriggerRequest(
                key=f"tick:{logical.isoformat()}",
                fingerprint=digest({"scheduled_for": logical.isoformat()}),
                logical_time=logical,
                window_start=logical - timedelta(seconds=spec.parameters.window_seconds),
                window_end=logical,
            ),
        )
        row.next_run_at = window.next_run_at.replace(tzinfo=None)
        return True

    async def _occupied(self, session: AsyncSession, row: Schedule) -> bool:
        if not row.active_run_id:
            return False
        run = await session.get(Run, row.active_run_id)
        if run is not None and run.status not in TERMINAL_STATUSES:
            return True
        row.active_run_id = None
        return False

    async def _accept(
        self, session: AsyncSession, row: Schedule, request: TriggerRequest
    ) -> ScheduleTrigger:
        """调用者持有计划行锁；保存点使目标接受失败不会留下部分 thread/run。"""
        spec = CreateScheduleCommand.model_validate(row.definition)
        trigger = ScheduleTrigger(
            schedule_id=row.id,
            revision=row.revision,
            trigger_key=request.key,
            input_digest=request.fingerprint,
            scheduled_for=aware(request.logical_time).replace(tzinfo=None)
            if request.logical_time
            else None,
            window_start=aware(request.window_start).replace(tzinfo=None),
            window_end=aware(request.window_end).replace(tzinfo=None),
            status="ACCEPTED",
            details=request.details,
        )
        session.add(trigger)
        await session.flush()
        if await self._occupied(session, row):
            trigger.status = "SKIPPED_OVERLAP"
            return trigger
        try:
            actor = await self.service_actor(session, row)
            async with session.begin_nested():
                run = await self._create_run(session, row, spec, actor, trigger)
            trigger.run_id = run.id
            row.active_run_id = run.id
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="schedule.trigger",
                    resource_id=row.uid,
                    payload={"trigger_id": trigger.uid, "run_id": run.uid, "revision": row.revision},
                ),
            )
        except DomainError as error:
            trigger.status = "BLOCKED"
            trigger.details = {
                **request.details,
                "error": {"code": error.code, "message": error.message},
            }
        return trigger

    async def _validate_target(
        self, session: AsyncSession, spec: CreateScheduleCommand, actor: Actor
    ) -> None:
        if spec.enabled and spec.target_kind == "RULE_EVALUATION":
            require_business_id(spec.parameters.business_id)
        if spec.target_kind in {"RULE_EVALUATION", "DATA_SCAN"}:
            await self._policy(session, spec, actor)
        if spec.parameters.scan:
            actor.require(Permission.DATA_READ)
            scan = spec.parameters.scan
            await ConnectionService(session, self.settings).snapshot(
                scan.connection_id, scan.connection_revision, actor
            )
        if spec.target_kind == "AGENT_ANALYSIS":
            from agent_platform.modules.agents.profiles import AgentProfileService

            service = AgentProfileService(session, self.settings)
            profile = await service.get(spec.parameters.profile_id or "", actor)
            if profile.visibility == "private":
                raise DomainError(
                    "AGENT_PRIVATE_SCHEDULE",
                    "私有 Agent 不能委托计划服务身份执行，请使用租户可见配置",
                    403,
                )
            revision = (
                spec.parameters.profile_revision
                if spec.version_mode == "fixed"
                else profile.active_revision
            )
            if revision is None:
                raise DomainError("AGENT_NOT_PUBLISHED", "计划需要已发布 Agent")
            snapshot = await service.snapshot(profile, revision, actor)
            from agent_platform.modules.agents.config_loader import AgentConfigLoader
            from agent_platform.modules.agents.prompt_contract import (
                PromptContractService,
                PromptInput,
            )

            agent_config = AgentConfigLoader.load(snapshot["config"]).config
            if agent_config.prompt.input_mode == "text" and spec.parameters.payload:
                raise DomainError(
                    "AGENT_INPUT_INVALID", "文本 Agent 计划不能带未使用的结构化 payload"
                )
            value = PromptInput(
                content=spec.parameters.content,
                structured_input=spec.parameters.payload
                if agent_config.prompt.input_mode == "json"
                else None,
            )
            PromptContractService.input(agent_config, value)
        if spec.target_kind == "REPLAY":
            actor.require(Permission.DATA_READ)
            source = await session.scalar(
                select(Run).where(
                    Run.uid == parse_public_uid(spec.parameters.source_run_id or ""),
                    RunService.visible_condition(actor),
                )
            )
            if (
                source is None
                or source.kind not in {"RULE", "SIMULATION"}
                or source.status not in TERMINAL_STATUSES
                # 计划使用独立服务身份，不能继承用户私有 Agent 数据的所有权，
                # 更不能通过公开的 SNAPSHOT_REPLAY 把私有来源转换成租户共享结果。
                or source.mode in {"AGENT_SIMULATION", "AGENT_REPLAY"}
            ):
                raise DomainError("REPLAY_SOURCE_UNAVAILABLE", "计划回放来源不可用")
            resolve_business_id(
                source_business_id=source.business_id,
                supplied_business_id=spec.parameters.business_id,
            )
            from agent_platform.modules.policies.contract_version import require_current_policy

            if source.policy_id is not None:
                from agent_platform.modules.changes.service import RuleService

                await RuleService(session, self.settings).require_policy_by_id(source.policy_id, actor, lock=True)
            if spec.parameters.candidate_change_id:
                from agent_platform.modules.changes.service import RuleService

                candidate = await RuleService(session, self.settings).get(
                    spec.parameters.candidate_change_id, actor)
                from agent_platform.modules.changes.models import ChangeStatus

                if candidate.status == ChangeStatus.ARCHIVED:
                    raise DomainError("CHANGE_ARCHIVED", "已归档候选不能用于计划回放", 409)
                if candidate.policy_id != source.policy_id:
                    raise DomainError("REPLAY_POLICY_MISMATCH", "候选不属于源策略", 409)
                require_current_policy(candidate.bundle)
            else:
                require_current_policy(source.bundle)

    @staticmethod
    async def _policy(
        session: AsyncSession, spec: CreateScheduleCommand, actor: Actor
    ) -> tuple[Policy, PolicyVersion]:
        policy = await session.scalar(
            select(Policy).where(
                Policy.uid == parse_public_uid(spec.parameters.policy_id or ""), Policy.tenant_id == actor.tenant_id
            ).with_for_update().execution_options(populate_existing=True)
        )
        if policy is None:
            raise DomainError("POLICY_NOT_FOUND", "计划目标策略不存在", 404)
        from agent_platform.modules.policies.lifecycle import require_policy_available

        require_policy_available(policy)
        version_number = (
            spec.parameters.policy_version
            if spec.version_mode == "fixed"
            else policy.active_version
        )
        if spec.version_mode == "fixed" and version_number is not None:
            from agent_platform.modules.changes.rollout import PolicyTrafficService

            await PolicyTrafficService(session).require_full_release(policy, version_number)
        version = await session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == policy.id, PolicyVersion.version == version_number
            )
        )
        if version is None:
            raise DomainError("POLICY_NOT_PUBLISHED", "计划目标策略版本未发布", 409)
        from agent_platform.modules.policies.contract_version import require_current_policy

        require_current_policy(version.bundle)
        return policy, version

    async def _create_run(
        self,
        session: AsyncSession,
        row: Schedule,
        spec: CreateScheduleCommand,
        actor: Actor,
        trigger: ScheduleTrigger,
    ) -> Run:
        parameters = spec.parameters
        payload: JsonObject = {
            **parameters.payload,
            "window_start": aware(trigger.window_start).isoformat(),
            "window_end": aware(trigger.window_end).isoformat(),
            "schedule_id": row.uid,
            "schedule_revision": row.revision,
        }
        request_id = f"schedule:{trigger.uid}"
        if spec.target_kind == "AGENT_ANALYSIS":
            from agent_platform.modules.agents.conversations import ConversationService
            from agent_platform.modules.agents.profiles import AgentProfileService

            profile = await AgentProfileService(session, self.settings).get(
                parameters.profile_id or "", actor
            )
            revision = (
                parameters.profile_revision
                if spec.version_mode == "fixed"
                else profile.active_revision
            )
            if revision is None:
                raise DomainError("AGENT_NOT_PUBLISHED", "计划需要已发布 Agent")
            from agent_platform.modules.agents.config_loader import AgentConfigLoader
            from agent_platform.modules.agents.schemas import (
                ScheduledAgentInput,
            )

            snapshot = await AgentProfileService(session, self.settings).snapshot(
                profile, revision, actor
            )
            config = AgentConfigLoader.load(snapshot["config"]).config
            json_mode = config.prompt.input_mode == "json"
            if not json_mode and parameters.payload:
                raise DomainError(
                    "AGENT_INPUT_INVALID", "文本 Agent 计划不能带未使用的结构化 payload"
                )
            content = parameters.content
            return await ConversationService(self.database, self.settings).accept_scheduled(
                session,
                ScheduledAgentInput(
                    profile_id=parameters.profile_id or "",
                    profile_revision=revision,
                    content=content,
                    structured_input=parameters.payload if json_mode else None,
                    schedule_context={
                        key: payload[key]
                        for key in (
                            "window_start",
                            "window_end",
                            "schedule_id",
                            "schedule_revision",
                        )
                    },
                    request_id=request_id,
                    policy_id=parameters.policy_id,
                    timeout_seconds=spec.timeout_seconds,
                    max_attempts=spec.max_attempts,
                ),
                actor,
            )
        if spec.target_kind == "REPLAY":
            from agent_platform.modules.changes.service import RuleService

            await self._validate_target(session, spec, actor)
            source = await session.scalar(select(Run).where(Run.uid == parse_public_uid(parameters.source_run_id or ""), RunService.visible_condition(actor)))
            if source is None:
                raise DomainError("REPLAY_SOURCE_UNAVAILABLE", "回放来源不可用")
            bundle = source.bundle
            candidate_revision = None
            if parameters.candidate_change_id:
                candidate = await RuleService(session, self.settings).get(
                    parameters.candidate_change_id, actor
                )
                if candidate.policy_id != source.policy_id:
                    raise DomainError("REPLAY_POLICY_MISMATCH", "候选不属于源策略")
                bundle, candidate_revision = candidate.bundle, candidate.revision
            return await self.runs.accept_generic(
                session,
                GenericRunCommand(
                    kind="REPLAY",
                    mode="SNAPSHOT_REPLAY",
                    request_id=request_id,
                    scenario="snapshot-replay",
                    business_id=resolve_business_id(
                        source_business_id=source.business_id,
                        supplied_business_id=parameters.business_id,
                    ),
                    payload={
                        **payload,
                        "source_run_id": source.uid,
                        "source_inputs": source.inputs,
                        "candidate_change_id": parameters.candidate_change_id,
                        "candidate_revision": candidate_revision,
                    },
                    snapshot=PolicyBundle.model_validate(bundle).model_dump(mode="json"),
                    policy_id=await session.scalar(select(Policy.uid).where(Policy.id == source.policy_id)),
                    policy_version=source.policy_version
                    if not parameters.candidate_change_id
                    else None,
                    candidate_change_id=parameters.candidate_change_id,
                    candidate_revision=candidate_revision,
                    deadline_seconds=spec.timeout_seconds,
                    max_attempts=spec.max_attempts,
                ),
                actor,
                origin=RunOrigin(kind=RunSourceKind.SCHEDULE),
            )
        policy, version = await self._policy(session, spec, actor)
        if spec.target_kind == "RULE_EVALUATION":
            return await self.runs.accept_generic(
                session,
                GenericRunCommand(
                    kind="RULE",
                    mode="SCHEDULED",
                    business_id=require_business_id(parameters.business_id),
                    request_id=request_id,
                    scenario=policy.scenario,
                    payload=payload,
                    snapshot=version.bundle,
                    policy_id=policy.uid,
                    policy_version=version.version,
                    deadline_seconds=spec.timeout_seconds,
                    max_attempts=spec.max_attempts,
                ),
                actor,
                origin=RunOrigin(kind=RunSourceKind.SCHEDULE),
            )
        scan = parameters.scan
        if scan is None:
            raise DomainError("SCAN_CONFIG_REQUIRED", "扫描配置缺失")
        actor.require(Permission.DATA_READ)
        connection = await ConnectionService(session, self.settings).snapshot(
            scan.connection_id, scan.connection_revision, actor
        )
        return await self.runs.accept_generic(
            session,
            GenericRunCommand(
                kind="SCHEDULE",
                mode="DATA_SCAN",
                request_id=request_id,
                scenario=policy.scenario,
                payload=payload,
                snapshot={
                    "scan": scan.model_dump(mode="json"),
                    "connection": connection.model_dump(mode="json"),
                    "policy_bundle": version.bundle,
                    "policy_id": policy.uid,
                    "policy_version": version.version,
                    "scenario": policy.scenario,
                    "schedule_revision": row.revision,
                    "max_attempts": spec.max_attempts,
                },
                policy_id=policy.uid,
                policy_version=version.version,
                deadline_seconds=spec.timeout_seconds,
                max_attempts=spec.max_attempts,
            ),
            actor,
            origin=RunOrigin(kind=RunSourceKind.SCHEDULE),
        )

    @staticmethod
    async def describe_many(session: AsyncSession, rows: list_type[Schedule]) -> list_type[JsonObject]:
        """有界批量解析服务身份与占用运行，公开协议不暴露数字键。"""
        if not rows:
            return []
        identities = {identifier: uid for identifier, uid in await session.execute(select(Identity.id, Identity.uid).where(Identity.id.in_({row.service_identity_id for row in rows})))}
        run_ids = {row.active_run_id for row in rows if row.active_run_id is not None}
        runs = {identifier: uid for identifier, uid in await session.execute(select(Run.id, Run.uid).where(Run.id.in_(run_ids)))} if run_ids else {}
        def policy_uid(row: Schedule) -> str | None:
            parameters = row.definition.get("parameters")
            value = parameters.get("policy_id") if isinstance(parameters, dict) else None
            return value if isinstance(value, str) else None
        policy_uids = {value for row in rows if (value := policy_uid(row)) is not None}
        policy_names = {uid: name for uid, name in await session.execute(
            select(Policy.uid, Policy.name).where(Policy.uid.in_(policy_uids), Policy.tenant_id.in_({row.tenant_id for row in rows}))
        )} if policy_uids else {}
        return [{**row.definition, "policy_name": policy_names.get(policy_uid(row) or ""), "id": row.uid, "revision": row.revision, "enabled": row.enabled,
            "service_identity_id": identities[row.service_identity_id],
            "next_run_at": aware(row.next_run_at).isoformat(), "effective_at": aware(row.effective_at).isoformat(),
            "active_run_id": runs.get(row.active_run_id) if row.active_run_id is not None else None,
            "scan_cursor": row.scan_cursor, "created_at": aware(row.created_at).isoformat()} for row in rows]

    @staticmethod
    async def describe_triggers(session: AsyncSession, rows: list_type[ScheduleTrigger]) -> list_type[JsonObject]:
        """触发历史按集合联接父资源，保留各次固定窗口和运行。"""
        if not rows:
            return []
        schedules = {identifier: uid for identifier, uid in await session.execute(select(Schedule.id, Schedule.uid).where(Schedule.id.in_({row.schedule_id for row in rows})))}
        run_ids = {row.run_id for row in rows if row.run_id is not None}
        runs = {identifier: uid for identifier, uid in await session.execute(select(Run.id, Run.uid).where(Run.id.in_(run_ids)))} if run_ids else {}
        return [{"id": row.uid, "schedule_id": schedules[row.schedule_id], "revision": row.revision,
            "status": row.status, "scheduled_for": aware(row.scheduled_for).isoformat() if row.scheduled_for else None,
            "window_start": aware(row.window_start).isoformat(), "window_end": aware(row.window_end).isoformat(),
            "run_id": runs.get(row.run_id) if row.run_id is not None else None,
            "details": row.details, "created_at": aware(row.created_at).isoformat()} for row in rows]
