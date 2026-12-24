"""可靠运行用例：MySQL 幂等接受、数据库时钟租约、fencing、补投及重试。"""

import asyncio
import json
import secrets
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import ColumnElement, and_, event, false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.applications.models import RunAccessContext
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.rollout import PolicyTrafficService, SelectedVersion
from agent_platform.modules.deliveries.destination_binding import DestinationBindings
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEvidence
from agent_platform.modules.policies.lifecycle import (
    require_policy_available,
    require_policy_executable,
)
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.runs.business_identity import (
    BusinessIdLimits,
    require_business_id,
    resolve_business_id,
)
from agent_platform.modules.runs.environment import RuntimeEnvironment, RuntimeEnvironmentCollector
from agent_platform.modules.runs.evidence import FailureEvidence
from agent_platform.modules.runs.fallback import FallbackDecision, RunFallback
from agent_platform.modules.runs.metrics import RunMetricBuilder, RunMetricReceipt
from agent_platform.modules.runs.models import (
    TERMINAL_STATUSES,
    Run,
    RunAttempt,
    RunSnapshot,
    RunStatus,
)
from agent_platform.modules.runs.schemas import (
    AgentRecoveryCommand,
    CompleteRunCommand,
    EvaluationCommand,
    GenericRunCommand,
    KafkaEvaluationCommand,
    PolicyEvaluationTarget,
    ReprocessRunCommand,
    RunClaim,
    RunLimits,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.workloads import RunWorkload
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.execution_errors import FailureOrigin, failure_origin
from agent_platform.shared.json import canonical_json, check_size, digest
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    RunKind,
    RunLabels,
)
from agent_platform.shared.observability.registry import NullMetrics
from agent_platform.shared.request_context import request_trace_id
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject


@dataclass(frozen=True, kw_only=True)
class _EvaluationSnapshot:
    """运行模块内部持有锁定版本；不向HTTP或模型暴露ORM对象。"""

    command: EvaluationCommand
    policy: Policy
    selection: SelectedVersion
    origin: RunOrigin


@dataclass(frozen=True, kw_only=True)
class _AcceptedVersion:
    """同一事务内复用的已确认版本、投递快照与数据库时钟。"""

    policy_id: int | None
    bundle_digest: str
    delivery: JsonObject | None
    now: datetime


@dataclass(frozen=True, kw_only=True)
class _GenericRequest:
    """一次内部接受的输入事实，来源仅由可信调用者传入。"""

    command: GenericRunCommand
    origin: RunOrigin
    request_digest: str


@dataclass(frozen=True, kw_only=True)
class _ScanOrigin(RunOrigin):
    """仅批处理内部使用。授权和版本不能脱离原事务、调用身份和已核验命令复用。"""

    request: _GenericRequest
    version: _AcceptedVersion
    session: AsyncSession
    actor: Actor


class KafkaEvaluationFailure(DomainError):
    """接受失败携带固定版本事实，仍沿原错误分类决定重试而不吞数据库异常。"""

    def __init__(self, error: DomainError, evidence: KafkaInputEvidence) -> None:
        super().__init__(error.code, error.message, error.status_code)
        self.evidence = evidence


class RunService:
    """每个方法自己创建短 Session；外部 I/O 绝不跨数据库事务执行。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        environment: RuntimeEnvironmentCollector | None = None,
        *,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.environment = environment or RuntimeEnvironmentCollector()
        self.metrics = metrics if metrics is not None else NullMetrics()

    @staticmethod
    def _resume_deadline(
        now: datetime, requested_seconds: int | float | None, fixed_deadline: datetime | None
    ) -> datetime | None:
        """Shorten a resumed run without desynchronizing fixed application access."""
        requested = (
            now + timedelta(seconds=requested_seconds)
            if requested_seconds is not None
            else None
        )
        if fixed_deadline is None:
            return requested
        if requested is None:
            return fixed_deadline
        return min(fixed_deadline, requested)

    @staticmethod
    def _should_freeze_delivery(command: GenericRunCommand) -> bool:
        """模拟和回放只评估固定快照，不能锁定现行投递目标。"""
        return command.kind == "RULE" and command.mode not in {
            "SIMULATION",
            "REPLAY",
            "SNAPSHOT_REPLAY",
            "AGENT_SIMULATION",
            "AGENT_REPLAY",
        }

    def _pin_default_mcp(self, session: AsyncSession, row: Run) -> None:
        """仅在接受新运行的同一事务固定非秘密授权，重试、回放和历史运行不补写。"""
        from agent_platform.modules.bots.schemas import Limits

        context = row.bundle.get(Limits.SNAPSHOT)
        if isinstance(context, dict) and context.get("external") is True:
            return
        if (
            not self.settings.grafana_mcp_enabled
            or self.settings.grafana_mcp_url is None
            or Permission.DATA_READ not in row.permissions
        ):
            return
        if row.kind != "AGENT" and not (
            row.kind in {"RULE", "SIMULATION"} and row.bundle.get("model_bindings")
        ):
            return
        session.add(
            RunSnapshot(
                run_id=row.id,
                snapshot_key=GrafanaMCP.SNAPSHOT_KEY,
                payload=GrafanaMCP.snapshot(self.settings.grafana_mcp_url),
                attempt=0,
            )
        )

    async def submit(
        self, command: EvaluationCommand, actor: Actor, *, origin: RunOrigin | None = None
    ) -> Run:
        """独立事务接受；同事务关联消息的调用者使用 accept_evaluation。"""
        async with self.database.sessions() as session:
            try:
                row = await self.accept_evaluation(session, command, actor, origin=origin)
                await session.commit()
                if row.status == RunStatus.QUEUED:
                    self.database.wake_run(row.kind, row.uid)
                return row
            except IntegrityError:
                await session.rollback()
                existing = await self._find_request(session, actor, scenario=command.scenario, request_id=command.request_id)
                if existing:
                    return self._same_request(existing, digest(command.model_dump(mode="json")))
                raise

    async def accept_evaluation(
        self,
        session: AsyncSession,
        command: EvaluationCommand,
        actor: Actor,
        *,
        origin: RunOrigin | None = None,
        target: PolicyEvaluationTarget | None = None,
    ) -> Run:
        """固定已发布版本并 flush，由调用方提交消息关联与运行的原子事务。

        不调用外部系统。调用方需序列化其来源资源；仍以策略行锁及唯一键保护
        多来源竞争，IntegrityError 必须由外层回滚后按同一请求重试。
        business_id 是独立业务关联，写入实列并覆盖根输入同名值；不改变 data 原文。
        """
        origin = origin or RunOrigin()
        actor.require(Permission.EXECUTE)
        require_business_id(command.business_id)
        payload = command.model_dump(mode="json")
        check_size(payload, self.settings.payload_max_bytes)
        input_digest = digest(payload)
        existing = await self._find_request(session, actor, scenario=command.scenario, request_id=command.request_id)
        if existing:
            if target is not None and existing.policy_id != await session.scalar(
                select(Policy.id).where(
                    Policy.uid == parse_public_uid(target.policy_id),
                    Policy.tenant_id == actor.tenant_id,
                )
            ):
                raise DomainError("POLICY_TARGET_MISMATCH", "幂等运行不属于固定策略", 409)
            return self._same_request(existing, input_digest)
        policy = await session.scalar(
            select(Policy)
            .where(
                Policy.tenant_id == actor.tenant_id,
                Policy.scenario == command.scenario,
                *([Policy.uid == parse_public_uid(target.policy_id)] if target is not None else []),
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if policy is None:
            raise DomainError("POLICY_NOT_PUBLISHED", "场景没有已发布策略", 409)
        existing = await self._find_request(session, actor, scenario=command.scenario, request_id=command.request_id)
        if existing:
            return self._same_request(existing, input_digest)
        require_policy_executable(policy)
        selection = await PolicyTrafficService(session).select_online(policy, command.subject_id)
        from agent_platform.modules.policies.contract_version import require_current_policy

        require_current_policy(selection.version.bundle)
        return await self._persist_evaluation(
            session,
            _EvaluationSnapshot(command=command, policy=policy, selection=selection, origin=origin),
            actor,
        )

    async def _persist_evaluation(
        self, session: AsyncSession, snapshot: _EvaluationSnapshot, actor: Actor
    ) -> Run:
        """复用统一运行写入；版本由调用者在策略锁内固定，不重新选择latest。"""
        command, origin = snapshot.command, snapshot.origin
        selection = snapshot.selection
        business_id = require_business_id(command.business_id)
        payload = command.model_dump(mode="json")
        check_size(payload, self.settings.payload_max_bytes)
        input_digest = digest(payload)
        now = await database_now(session)
        row = Run(
            tenant_id=actor.tenant_id,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            scenario=command.scenario,
            request_id=command.request_id,
            business_id=business_id,
            request_trace_id=request_trace_id.get(),
            source_kind=origin.kind,
            source_message_id=await self._message_id(session, origin.message_id, actor),
            source_run_id=await self._source_id(session, origin.run_id, actor),
            input_digest=input_digest,
            policy_id=snapshot.policy.id,
            policy_version=selection.version.version,
            bundle_digest=selection.version.content_digest,
            delivery_snapshot=await DestinationBindings.freeze(
                session, selection.version.bundle, actor.tenant_id
            ),
            bundle=selection.version.bundle,
            rollout_publication_id=selection.publication_id,
            rollout_decision=selection.decision.model_dump(mode="json")
            if selection.decision
            else None,
            inputs={
                **command.data,
                "request_id": command.request_id,
                "business_id": business_id,
                "scenario": command.scenario,
                "subject_id": command.subject_id,
                "event_time": payload["event_time"],
                "data": command.data,
            },
            permissions=sorted(actor.permissions),
            max_attempts=self.settings.run_max_attempts,
            deadline=now + timedelta(seconds=self.settings.run_deadline_seconds),
            as_of_time=now,
            next_attempt_at=now,
        )
        session.add(row)
        await session.flush()
        self._pin_default_mcp(session, row)
        record_audit(
            session,
            actor,
            AuditEvent(
                action="run.accept",
                resource_id=row.uid,
                payload={
                    "policy_version": row.policy_version,
                    "bundle_digest": row.bundle_digest,
                    "request_trace_id": row.request_trace_id,
                    **({"rollout": row.rollout_decision} if row.rollout_decision else {}),
                },
            ),
        )
        return row

    async def accept_kafka_evaluation(
        self, session: AsyncSession, command: KafkaEvaluationCommand, actor: Actor
    ) -> tuple[Run, "KafkaInputEvidence"]:
        """同一策略锁内读取版本、映射并写入运行；失败保留安全接受证据。"""
        from agent_platform.modules.policies.contract_version import require_current_policy
        from agent_platform.modules.policies.kafka_input_contracts import KafkaInputs
        from agent_platform.modules.policies.kafka_input_mapping import (
            KafkaInputError,
            KafkaInputMapper,
            MessageSchemaContract,
        )

        evidence = KafkaInputEvidence(trigger_revision=command.trigger_revision)
        try:
            actor.require(Permission.EXECUTE)
            if len(command.raw_value) > command.message_max_bytes:
                raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息为空或体积超限")
            try:
                raw = json.loads(command.raw_value)
                canonical_json(raw).encode("utf-8")
                sample = JSON_OBJECT_ADAPTER.validate_python(raw)
            except (ValueError, RecursionError):
                raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息不是有效JSON对象") from None
            if command.source_schema is not None:
                evidence.trigger_schema_digest = digest(command.source_schema)
                MessageSchemaContract.validate_value(command.source_schema, sample)
            policy = await session.scalar(
                select(Policy)
                .where(
                    Policy.uid == parse_public_uid(command.policy_id),
                    Policy.tenant_id == actor.tenant_id,
                    Policy.scenario == command.scenario,
                )
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
            if policy is None:
                raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
            require_policy_executable(policy)
            traffic = PolicyTrafficService(session)
            version = await traffic.version(policy, policy.active_version)
            require_current_policy(version.bundle)
            if policy.rollout_publication_id is None:
                evidence.policy_version, evidence.bundle_digest = (
                    version.version,
                    version.content_digest,
                )
            baseline_mapping = KafkaInputs.by_trigger(version.bundle.get("kafka_inputs")).get(
                command.trigger_id
            )
            try:
                request_id, subject_id = KafkaInputMapper.routing_identity(baseline_mapping, sample)
            except DomainError:
                # 没有活动灰度时，身份字段被拒绝也能确定实际使用的映射。
                if policy.rollout_publication_id is None and baseline_mapping is not None:
                    evidence.mapping_digest = digest(baseline_mapping.model_dump(mode="json"))
                raise
            existing = await self._find_request(
                session, actor, scenario=policy.scenario, request_id=request_id
            )
            if existing is not None:
                if existing.policy_id != policy.id:
                    raise DomainError("POLICY_TARGET_MISMATCH", "幂等运行不属于固定策略", 409)
                evidence.policy_version, evidence.bundle_digest = (
                    existing.policy_version,
                    existing.bundle_digest,
                )
                original_mapping = KafkaInputs.by_trigger(existing.bundle.get("kafka_inputs")).get(
                    command.trigger_id
                )
                evaluation = KafkaInputMapper.evaluation(
                    original_mapping, sample, policy.scenario, evidence, raw_value=command.raw_value
                )
                return self._same_request(
                    existing, digest(evaluation.model_dump(mode="json"))
                ), evidence

            selection = await traffic.select_online(policy, subject_id, stable=version)
            require_current_policy(selection.version.bundle)
            evidence.policy_version = selection.version.version
            evidence.bundle_digest = selection.version.content_digest
            mapping = (
                baseline_mapping
                if selection.version.version == version.version
                else (
                    KafkaInputs.by_trigger(selection.version.bundle.get("kafka_inputs")).get(
                        command.trigger_id
                    )
                )
            )
            evaluation = KafkaInputMapper.evaluation(
                mapping, sample, policy.scenario, evidence, raw_value=command.raw_value
            )
            if mapping is not None:
                KafkaInputMapper.validate_inputs(
                    evaluation, selection.version.bundle.get("input_schema", {}), mapping
                )
            run = await self._persist_evaluation(
                session,
                _EvaluationSnapshot(
                    command=evaluation,
                    policy=policy,
                    selection=selection,
                    origin=command.origin,
                ),
                actor,
            )
            return run, evidence
        except DomainError as error:
            if isinstance(error, KafkaInputError):
                evidence.diagnostics = error.diagnostics
            raise KafkaEvaluationFailure(error, evidence) from error
        except ValidationError:
            raise KafkaEvaluationFailure(
                DomainError("INVALID_KAFKA_MAPPING", "已发布消息映射无效", 422), evidence
            ) from None

    async def submit_generic(self, command: GenericRunCommand, actor: Actor) -> Run:
        """独立事务接受通用任务；需要跨模块原子性时使用 accept_generic。"""
        async with self.database.sessions() as session:
            try:
                row = await self.accept_generic(session, command, actor)
                await session.commit()
                return row
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(Run).where(
                        Run.tenant_id == actor.tenant_id,
                        Run.client_id == actor.internal_id,
                        Run.kind == command.kind,
                        Run.scenario == command.scenario,
                        Run.request_id == command.request_id,
                    )
                )
                if existing:
                    return self._same_request(
                        existing,
                        digest(
                            command.model_dump(
                                mode="json",
                                exclude={"business_id"} if command.business_id is None else set(),
                            )
                        ),
                    )
                raise

    async def accept_generic(
        self,
        session: AsyncSession,
        command: GenericRunCommand,
        actor: Actor,
        *,
        origin: RunOrigin | None = None,
    ) -> Run:
        """在调用方事务中接受并 flush，不 commit；用于 thread/trigger/run 原子提交。

        调用方先锁定其 thread/schedule 行并负责回滚和提交。唯一键冲突不能被忽略，
        如不存在上游互斥锁，应由最外层事务重试并重新读取相同幂等请求。
        新策略运行必须有业务编号；回放仅保存关联，不改写待消费的源输入。
        """
        origin = origin or RunOrigin()
        actor.require(Permission.EXECUTE)
        if isinstance(origin, _ScanOrigin):
            if origin.session is not session or origin.actor is not actor or origin.request.command is not command:
                raise DomainError("SCAN_BATCH_INVALID", "不能跨事务或请求复用扫描授权", 409)
            # 子批已在当前事务统一核验幂等键和值，批末统一 flush、固定扩展及审计。
            return await self._stage_generic(session, origin.request, actor, origin.version)
        request_digest = self._generic_digest(command)
        lookup = select(Run).where(
            Run.tenant_id == actor.tenant_id,
            Run.client_id == actor.internal_id,
            Run.kind == command.kind,
            Run.scenario == command.scenario,
            Run.request_id == command.request_id,
        )
        existing = await session.scalar(lookup)
        if existing:
            return self._same_request(existing, request_digest)
        policy = await self._lock_policy(session, command, actor)
        if command.policy_id is not None:
            # 等待管理写锁时可能有相同请求完成，优先返回原始事实。
            repeated = await session.scalar(lookup)
            if repeated is not None:
                return self._same_request(repeated, request_digest)
        version = await self._published_version(session, command, actor, policy)
        request = _GenericRequest(command=command, origin=origin, request_digest=request_digest)
        row = await self._stage_generic(session, request, actor, version)
        await session.flush()
        self._record_accepted(session, row, actor)
        return row

    def _generic_digest(self, command: GenericRunCommand) -> str:
        # 非策略任务没有此业务字段，不能因新增默认 null 改变已有请求摘要。
        data = command.model_dump(
            mode="json", exclude={"business_id"} if command.business_id is None else set()
        )
        check_size(data, self.settings.payload_max_bytes)
        return digest(data)

    async def accept_scan_batch(
        self, session: AsyncSession, commands: tuple[GenericRunCommand, ...], actor: Actor
    ) -> None:
        """调用方已锁定计划并核验父租约。子批同策略、同版本，重复事件须匹配原请求。

        每批只冻结一次投递目标。全部写入与审计同事务提交，异常回滚整批；
        下一次重读通过稳定事件键跳过已提交的子批。
        """
        actor.require(Permission.EXECUTE)
        if not commands or len(commands) > RunLimits.SCAN_ACCEPT_BATCH:
            raise DomainError("SCAN_BATCH_INVALID", "扫描接受批次大小无效")
        first = commands[0]
        requests: dict[str, _GenericRequest] = {}
        for command in commands:
            if (
                command.kind != "RULE" or command.mode != "DATA_SCAN_EVENT"
                or command.policy_id != first.policy_id
                or command.policy_version != first.policy_version
                or command.scenario != first.scenario
                or command.candidate_change_id is not None
                or command.candidate_revision is not None
            ):
                raise DomainError("SCAN_BATCH_INVALID", "扫描批次必须引用同一发布版本")
            request = _GenericRequest(
                command=command, origin=RunOrigin(kind=RunSourceKind.SCHEDULE),
                request_digest=self._generic_digest(command),
            )
            previous = requests.get(command.request_id)
            if previous and previous.request_digest != request.request_digest:
                raise DomainError("IDEMPOTENCY_CONFLICT", "同一事件标识已绑定不同输入", 409)
            requests[command.request_id] = request
        existing = await session.scalars(
            select(Run).options(load_only(Run.request_id, Run.input_digest)).where(
                Run.tenant_id == actor.tenant_id, Run.client_id == actor.internal_id,
                Run.kind == first.kind, Run.scenario == first.scenario,
                Run.request_id.in_(requests.keys()),
            )
        )
        for row in existing:
            self._same_request(row, requests.pop(row.request_id).request_digest)
        if not requests:
            return
        initial = next(iter(requests.values()))
        policy = await self._lock_policy(session, initial.command, actor)
        version = await self._published_version(session, initial.command, actor, policy)
        staged: list[Run] = []
        for item in requests.values():
            if item is not initial and digest(item.command.snapshot) != version.bundle_digest:
                raise DomainError("VERSION_NOT_PUBLISHED", "扫描批次策略快照不一致", 409)
            origin = _ScanOrigin(
                kind=RunSourceKind.SCHEDULE, request=item, version=version, session=session, actor=actor
            )
            staged.append(await self.accept_generic(session, item.command, actor, origin=origin))
        await session.flush()
        for accepted in staged:
            self._record_accepted(session, accepted, actor)

    @staticmethod
    async def _lock_policy(
        session: AsyncSession, command: GenericRunCommand, actor: Actor
    ) -> Policy | None:
        if command.policy_id is None:
            return None
        return await session.scalar(
            select(Policy)
            .where(
                Policy.uid == parse_public_uid(command.policy_id),
                Policy.tenant_id == actor.tenant_id,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )

    @staticmethod
    async def _published_version(
        session: AsyncSession, command: GenericRunCommand, actor: Actor, policy: Policy | None
    ) -> _AcceptedVersion:
        if command.policy_id is not None:
            if policy is None:
                raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
            require_policy_available(policy)
        if command.kind in {"RULE", "SIMULATION", "REPLAY"}:
            from agent_platform.modules.policies.contract_version import require_current_policy

            require_current_policy(command.snapshot)
        if command.kind in {"RULE", "SCHEDULE"} and policy is not None:
            require_policy_executable(policy)
        bundle_digest = digest(command.snapshot)
        if command.kind == "RULE":
            if policy is None:
                raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
            fixed = await session.scalar(
                select(PolicyVersion.content_digest)
                .join(Policy, Policy.id == PolicyVersion.policy_id)
                .where(
                    PolicyVersion.policy_id == policy.id,
                    PolicyVersion.version == command.policy_version,
                    PolicyVersion.tenant_id == actor.tenant_id,
                    Policy.scenario == command.scenario,
                )
            )
            if fixed != bundle_digest:
                raise DomainError(
                    "VERSION_NOT_PUBLISHED", "调度规则必须引用本租户已发布的完整版本", 409
                )
        return _AcceptedVersion(
            policy_id=policy.id if policy else None, bundle_digest=bundle_digest,
            delivery=await DestinationBindings.freeze(session, command.snapshot, actor.tenant_id)
            if RunService._should_freeze_delivery(command) else None,
            now=await database_now(session),
        )

    async def _stage_generic(
        self, session: AsyncSession, request: _GenericRequest, actor: Actor, version: _AcceptedVersion
    ) -> Run:
        command, origin, now = request.command, request.origin, version.now
        business_id = command.business_id
        if command.kind in BusinessIdLimits.POLICY_RUN_KINDS:
            business_id = require_business_id(business_id)
        row = Run(
            tenant_id=actor.tenant_id,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            kind=command.kind,
            mode=command.mode,
            scenario=command.scenario,
            request_id=command.request_id,
            business_id=business_id,
            request_trace_id=request_trace_id.get(),
            source_kind=origin.kind,
            source_message_id=await self._message_id(session, origin.message_id, actor),
            source_run_id=await self._source_id(session, origin.run_id, actor),
            input_digest=request.request_digest,
            policy_id=version.policy_id,
            policy_version=command.policy_version,
            candidate_change_id=await self._candidate_id(
                session, command.candidate_change_id, actor, version.policy_id
            ),
            candidate_revision=command.candidate_revision,
            delivery_snapshot=version.delivery,
            bundle=command.snapshot,
            bundle_digest=version.bundle_digest,
            # 回放保持原消费输入，编号只作新运行关联；其他策略输入以显式编号为准。
            inputs={**command.payload, "business_id": business_id}
            if command.kind in BusinessIdLimits.INPUT_RUN_KINDS
            else command.payload,
            permissions=sorted(actor.permissions),
            max_attempts=command.max_attempts or self.settings.run_max_attempts,
            deadline=(
                now + timedelta(seconds=command.deadline_seconds)
                if command.deadline_seconds is not None
                else None
            ),
            as_of_time=now,
            next_attempt_at=now,
        )
        session.add(row)
        return row

    def _record_accepted(self, session: AsyncSession, row: Run, actor: Actor) -> None:
        self._pin_default_mcp(session, row)
        record_audit(
            session,
            actor,
            AuditEvent(
                action="run.accept",
                resource_id=row.uid,
                payload={
                    "kind": row.kind,
                    "mode": row.mode,
                    "bundle_digest": row.bundle_digest,
                    "request_trace_id": row.request_trace_id,
                },
            ),
        )

    async def accept_reprocessing(
        self, session: AsyncSession, command: ReprocessRunCommand, actor: Actor
    ) -> Run:
        """从同租户终态创建新的正式运行，不覆盖历史版本、输入或证据。

        当前版在锁定策略后固定；原版复用完整历史 bundle。重新取数使用新 run
        的 as_of/deadline；可信当前操作者权限写入新运行，不能借用旧服务权限。
        """
        actor.require(Permission.READ)
        actor.require(Permission.DATA_READ)
        actor.require(Permission.EXECUTE)
        source = await session.scalar(
            select(Run).where(
                Run.uid == parse_public_uid(command.source_run_id),
                self.visible_condition(actor),
            )
        )
        if source is None or source.kind != "RULE":
            raise DomainError("REPROCESS_SOURCE_UNSUPPORTED", "需要已关联的正式策略运行", 409)
        if source.status not in TERMINAL_STATUSES:
            raise DomainError("REPROCESS_SOURCE_NOT_TERMINAL", "源运行尚未结束", 409)
        business_id = resolve_business_id(
            source_business_id=source.business_id, supplied_business_id=command.business_id
        )
        bundle, version = source.bundle, source.policy_version
        if command.use_current_version:
            policy = await session.scalar(
                select(Policy)
                .where(
                    Policy.id == source.policy_id,
                    Policy.tenant_id == actor.tenant_id,
                )
                .with_for_update()
            )
            if policy is None or policy.active_version is None:
                raise DomainError("POLICY_NOT_PUBLISHED", "场景没有已发布策略", 409)
            published = await session.scalar(
                select(PolicyVersion).where(
                    PolicyVersion.policy_id == policy.id,
                    PolicyVersion.version == policy.active_version,
                    PolicyVersion.tenant_id == actor.tenant_id,
                )
            )
            if published is None:
                raise DomainError("VERSION_UNAVAILABLE", "已发布策略版本无法读取", 503)
            bundle, version = published.bundle, published.version
        return await self.accept_generic(
            session,
            GenericRunCommand(
                kind="RULE",
                mode="REPROCESS",
                request_id=f"reprocess:{command.operation_id}",
                business_id=business_id,
                scenario=source.scenario,
                payload=source.inputs,
                snapshot=bundle,
                policy_id=await session.scalar(
                    select(Policy.uid).where(Policy.id == source.policy_id)
                ),
                policy_version=version,
                deadline_seconds=self.settings.run_deadline_seconds,
            ),
            actor,
            origin=RunOrigin(
                kind=RunSourceKind.REPROCESS, message_id=command.message_id, run_id=source.uid
            ),
        )

    @staticmethod
    async def _source_id(session: AsyncSession, uid: str | None, actor: Actor) -> int | None:
        """只在接受边界解析同租户来源，公开来源正文继续保留 UUID。"""
        if uid is None:
            return None
        identifier = await session.scalar(
            select(Run.id).where(
                Run.uid == parse_public_uid(uid), RunService.visible_condition(actor)
            )
        )
        if identifier is None:
            raise DomainError("NOT_FOUND", "来源运行不存在", 404)
        return identifier

    @staticmethod
    async def _message_id(session: AsyncSession, uid: str | None, actor: Actor) -> int | None:
        """消息来源只允许引用可信租户的持久原文记录。"""
        if uid is None:
            return None
        from agent_platform.adapters.kafka.models import KafkaInbox

        identifier = await session.scalar(
            select(KafkaInbox.id).where(
                KafkaInbox.uid == parse_public_uid(uid), KafkaInbox.tenant_id == actor.tenant_id
            )
        )
        if identifier is None:
            raise DomainError("MESSAGE_NOT_FOUND", "来源消息不存在", 404)
        return identifier

    @staticmethod
    async def _candidate_id(
        session: AsyncSession, uid: str | None, actor: Actor, policy_id: int | None
    ) -> int | None:
        """候选引用来自同租户资源，缺失时拒绝创建悬空证据。"""
        if uid is None:
            return None
        from agent_platform.modules.changes.models import Change

        candidate = (
            await session.execute(
                select(Change.id, Change.policy_id).where(
                    Change.uid == parse_public_uid(uid), Change.tenant_id == actor.tenant_id
                )
            )
        ).one_or_none()
        if candidate is None:
            raise DomainError("CHANGE_NOT_FOUND", "候选不存在", 404)
        if policy_id is not None and candidate.policy_id != policy_id:
            raise DomainError("POLICY_CONTEXT_MISMATCH", "候选不属于指定策略", 409)
        return candidate.id

    async def _find_request(
        self, session: AsyncSession, actor: Actor, *, scenario: str, request_id: str
    ) -> Run | None:
        return await session.scalar(
            select(Run).where(
                Run.tenant_id == actor.tenant_id,
                Run.client_id == actor.internal_id,
                Run.kind == "RULE",
                Run.scenario == scenario,
                Run.request_id == request_id,
            )
        )

    @staticmethod
    def _same_request(row: Run, input_digest: str) -> Run:
        if row.input_digest != input_digest:
            raise DomainError("IDEMPOTENCY_CONFLICT", "同一请求标识已绑定不同输入", 409)
        return row

    @staticmethod
    async def _actor(session: AsyncSession, row: Run) -> Actor:
        identity = await session.get(Identity, row.actor_id)
        if identity is None:
            raise DomainError("IDENTITY_NOT_FOUND", "运行身份不存在", 404)
        return Actor(
            id=identity.uid,
            internal_id=identity.id,
            tenant_id=row.tenant_id,
            username="run-worker",
            kind="service",
            permissions=frozenset(row.permissions),
        )

    async def claim(self, run_id: str, *, kind: str = "RULE") -> RunClaim | None:
        """领取成功提交后才观察排队；重复领取、回滚或恢复等待不增加计数。"""
        environment = await asyncio.to_thread(self.environment.capture)
        async with self.database.sessions.begin() as session:
            claim, receipt = await self._claim_in_transaction(session, run_id, kind, environment)
        receipt.emit(self.metrics)
        return claim

    async def _claim_in_transaction(
        self, session: AsyncSession, run_id: str, kind: str, environment: RuntimeEnvironment
    ) -> tuple[RunClaim | None, RunMetricReceipt]:
        """领取状态机与原子attempt事实；仅返回观测收据，事务内不修改进程累计值。"""
        row = await session.scalar(
            select(Run).where(Run.uid == parse_public_uid(run_id)).with_for_update()
        )
        if row is None or row.kind != kind or row.status in TERMINAL_STATUSES:
            return None, RunMetricReceipt()
        now = await database_now(session)
        if kind == "AGENT" and row.status in {
            RunStatus.RECOVERY_PENDING,
            RunStatus.WAITING_APPROVAL,
        }:
            return None, RunMetricReceipt()
        if kind == "AGENT" and row.status == RunStatus.RUNNING:
            if (
                (row.deadline is not None and row.deadline <= now)
                or row.lease_until is None
                or row.lease_until <= now
            ):
                await self._mark_agent_recovery(session, row)
            return None, RunMetricReceipt()
        if row.deadline is not None and row.deadline <= now:
            receipt = await self._terminal(session, row, RunStatus.TIMED_OUT, now)
            return None, receipt
        if row.status == RunStatus.RUNNING:
            if row.lease_until and row.lease_until > now:
                return None, RunMetricReceipt()
            await self._finish_attempt(session, row, "LEASE_EXPIRED", now)
        elif (
            row.status not in {RunStatus.QUEUED, RunStatus.RETRY_WAIT} or row.next_attempt_at > now
        ):
            return None, RunMetricReceipt()
        if kind != "AGENT" and row.attempt >= row.max_attempts:
            row.error = {"code": "ATTEMPTS_EXHAUSTED", "message": "执行重试次数耗尽"}
            receipt = await self._terminal(
                session, row, RunStatus.FAILED, now, origin=FailureOrigin.EXECUTION
            )
            return None, receipt
        receipt = RunMetricBuilder.claimed(row, now)
        row.attempt += 1
        row.attempt_token = secrets.token_hex(24)
        row.status = RunStatus.RUNNING
        row.trace = None
        row.error = None
        row.lease_until = self._lease_deadline(now, row.deadline)
        session.add(
            RunAttempt(
                run_id=row.id,
                attempt=row.attempt,
                token=row.attempt_token,
                status=RunStatus.RUNNING,
                started_at=now,
                environment=environment.model_copy(
                    update={"bundle_digest": row.bundle_digest}
                ).model_dump(mode="json"),
            )
        )
        identity = await session.get(Identity, row.actor_id)
        if identity is None:
            raise DomainError("IDENTITY_NOT_FOUND", "运行身份不存在", 404)
        claim = RunClaim(
            run_id=row.uid,
            internal_id=row.id,
            attempt=row.attempt,
            bundle=row.bundle,
            inputs=row.inputs,
            bundle_digest=row.bundle_digest,
            mode=row.mode,
            request_trace_id=row.request_trace_id,
            context=ExecutionContext(
                tenant_id=row.tenant_id,
                actor_id=identity.uid,
                run_id=row.uid,
                deadline=aware(row.deadline) if row.deadline is not None else None,
                as_of_time=aware(row.as_of_time),
                attempt_token=row.attempt_token,
                permissions=frozenset(row.permissions),
                workload=RunWorkload.resolve(row.kind, row.mode),
            ),
        )
        return claim, receipt

    @staticmethod
    def _validate_fence(row: Run | None, claim: RunClaim, now: datetime) -> Run:
        if (
            row is None
            or row.uid != claim.run_id
            or claim.context.run_id != claim.run_id
            or row.status != RunStatus.RUNNING
            or row.attempt != claim.attempt
            or row.attempt_token != claim.context.attempt_token
            or row.lease_until is None
            or row.lease_until <= now
            or (row.deadline is not None and row.deadline <= now)
        ):
            raise DomainError("STALE_ATTEMPT", "执行令牌已失效，拒绝写入", 409)
        return row

    @staticmethod
    async def assert_fenced(session: AsyncSession, claim: RunClaim) -> None:
        """只读校验使用共享锁，坚持锁后数据库时间，不阻塞同一 attempt 的并行读取。"""
        row = await session.scalar(
            select(Run).options(load_only(
                Run.uid, Run.status, Run.attempt, Run.attempt_token, Run.lease_until, Run.deadline
            )).where(Run.id == claim.internal_id, Run.tenant_id == claim.context.tenant_id)
            .with_for_update(read=True).execution_options(populate_existing=True)
        )
        RunService._validate_fence(row, claim, await database_now(session))

    @staticmethod
    async def lock_attempt(session: AsyncSession, claim: RunClaim) -> Run:
        """需串行化快照首次写或续租时独占，禁止依赖其他未加载字段。"""
        row = await session.scalar(
            select(Run).options(load_only(
                Run.uid, Run.status, Run.attempt, Run.attempt_token, Run.lease_until, Run.deadline
            )).where(Run.id == claim.internal_id, Run.tenant_id == claim.context.tenant_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        return RunService._validate_fence(row, claim, await database_now(session))

    @staticmethod
    async def fenced(session: AsyncSession, claim: RunClaim) -> Run:
        """所有可接受写入必须验证 token、状态、租约与总 deadline，旧 Worker 不得提交。"""
        row = await session.scalar(
            select(Run)
            .where(Run.id == claim.internal_id, Run.tenant_id == claim.context.tenant_id)
            .with_for_update()
        )
        return RunService._validate_fence(row, claim, await database_now(session))

    def _lease_deadline(self, now: datetime, deadline: datetime | None) -> datetime:
        """无总时限不等于永久租约，仍按短租约持续续租并验证writer。"""
        lease = now + timedelta(seconds=self.settings.run_lease_seconds)
        return min(lease, deadline) if deadline is not None else lease

    async def heartbeat(self, claim: RunClaim) -> None:
        """只有有效 attempt 可续租，无法复活过期或取消的运行。"""
        async with self.database.sessions.begin() as session:
            row = await self.lock_attempt(session, claim)
            now = await database_now(session)
            row.lease_until = self._lease_deadline(now, row.deadline)

    async def complete(self, claim: RunClaim, outcome: CompleteRunCommand) -> None:
        """独立事务提交成功结果；Agent 消息投影需要共事务时用 complete_in_transaction。"""
        async with self.database.sessions.begin() as session:
            receipt = await self.complete_in_transaction(session, claim, outcome)
        receipt.emit(self.metrics)

    async def complete_in_transaction(
        self, session: AsyncSession, claim: RunClaim, outcome: CompleteRunCommand
    ) -> RunMetricReceipt:
        """暂存结果/trace/审计并返回观测；调用者提交成功后emit，回滚则丢弃。"""
        check_size(
            {"result": outcome.result, "trace": outcome.trace}, self.settings.payload_max_bytes
        )
        if outcome.bundle_digest != claim.bundle_digest:
            raise DomainError("BUNDLE_DIGEST_MISMATCH", "引擎结果不属于固定策略包", 409)
        row = await self.fenced(session, claim)
        row.result = outcome.result
        row.trace = outcome.trace
        row.error = None
        receipt = await self._terminal(
            session, row, RunStatus.SUCCEEDED, await database_now(session)
        )
        await session.flush()
        return receipt

    async def expire_owned(self, claim: RunClaim, error: DomainError | None = None) -> bool:
        """已确认退出的执行者收尾超时，不复活租约，也不覆盖新 attempt 或取消结果。

        此接口仅提交 TIMED_OUT 和有限失败诊断，不允许提交业务结果。control 先
        超时收尾时，用持久 RunAttempt.token 验证原持有者，只补一次诊断，不改终态。
        Agent 调用者仍须确认自身 SDK writer 已结束，再更新 writer_stopped 投影。
        """
        async with self.database.sessions.begin() as session:
            changed, receipt = await self._expire_owned(session, claim, error)
        receipt.emit(self.metrics)
        return changed

    async def _expire_owned(
        self, session: AsyncSession, claim: RunClaim, error: DomainError | None
    ) -> tuple[bool, RunMetricReceipt]:
        """保持既有fence及一次诊断补充；已存在终态不重复生成终态观测。"""
        row = await session.scalar(
            select(Run)
            .where(Run.id == claim.internal_id, Run.tenant_id == claim.context.tenant_id)
            .with_for_update()
        )
        now = await database_now(session)
        if (
            row is None
            or row.uid != claim.run_id
            or claim.context.run_id != claim.run_id
            or row.attempt != claim.attempt
            or row.deadline is None
            or row.deadline > now
        ):
            return False, RunMetricReceipt()
        attempt = await session.scalar(
            select(RunAttempt).where(
                RunAttempt.run_id == row.id,
                RunAttempt.attempt == claim.attempt,
            )
        )
        if attempt is None or attempt.token != claim.context.attempt_token:
            return False, RunMetricReceipt()
        if row.status == RunStatus.TIMED_OUT:
            # control 先收尾时，仅原 attempt 可补一次失败诊断；不改终态、结果或时间。
            if error is None or attempt.failure_evidence is not None:
                return False, RunMetricReceipt()
            await self._failure_evidence(session, row, error)
            return True, RunMetricReceipt()
        if (
            row.status not in {RunStatus.RUNNING, RunStatus.RECOVERY_PENDING}
            or row.attempt_token != claim.context.attempt_token
        ):
            return False, RunMetricReceipt()
        if error is not None:
            await self._failure_evidence(session, row, error)
        receipt = await self._terminal(
            session,
            row,
            RunStatus.TIMED_OUT,
            now,
            origin=failure_origin(error) if error is not None else FailureOrigin.TIMEOUT,
        )
        return True, receipt

    async def fail(self, claim: RunClaim, error: DomainError, *, retryable: bool = False) -> None:
        """只有明确的暂时性错误允许有限退避；调用方不可提交底层异常正文。"""
        receipt = RunMetricReceipt()
        async with self.database.sessions.begin() as session:
            row = await self.fenced(session, claim)
            now = await database_now(session)
            row.error = {"code": error.code, "message": error.message}
            await self._failure_evidence(session, row, error)
            retry_at = now + timedelta(seconds=min(2**row.attempt, 30))
            if (
                retryable
                and row.attempt < row.max_attempts
                and (row.deadline is None or retry_at < row.deadline)
            ):
                await self._finish_attempt(session, row, RunStatus.RETRY_WAIT, now)
                row.status = RunStatus.RETRY_WAIT
                row.next_attempt_at = retry_at
                row.attempt_token = None
                row.lease_until = None
                row.last_dispatch_at = None
                row.dispatch_state = "PENDING"
            else:
                receipt = await self._terminal(
                    session, row, RunStatus.FAILED, now, origin=failure_origin(error)
                )
        receipt.emit(self.metrics)

    async def _failure_evidence(self, session: AsyncSession, row: Run, error: DomainError) -> None:
        """宿主已持有 run 行锁；有限证据归属本 attempt，重试不覆盖历史诊断。"""
        evidence = FailureEvidence.build(error, self.settings.payload_max_bytes)
        attempt = await session.scalar(
            select(RunAttempt).where(
                RunAttempt.run_id == row.id,
                RunAttempt.attempt == row.attempt,
            )
        )
        if attempt is not None:
            attempt.failure_evidence = evidence
        trace = evidence["trace"]
        if isinstance(trace, list):
            # build 保证 trace 是 JSON 对象列表；通过完整 payload 校验保护最终存储预算。
            row.trace = [item for item in trace if isinstance(item, dict)]
        if evidence["trace_truncated"]:
            row.error = {
                **(row.error or {}),
                "trace_truncated": True,
                "omitted_nodes": evidence["omitted_nodes"],
            }

    @staticmethod
    async def _finish_attempt(session: AsyncSession, row: Run, status: str, now: datetime) -> None:
        attempt = await session.scalar(
            select(RunAttempt).where(RunAttempt.run_id == row.id, RunAttempt.attempt == row.attempt)
        )
        if attempt:
            attempt.status = status
            attempt.ended_at = now

    async def _terminal(
        self,
        session: AsyncSession,
        row: Run,
        status: RunStatus,
        now: datetime,
        *,
        origin: FailureOrigin | None = None,
    ) -> RunMetricReceipt:
        """锁内一次固定执行与兜底事实，意图同事务；原状态及成功指标不受兜底影响。"""
        resolved_origin = (
            origin
            if origin is not None
            else (FailureOrigin.TIMEOUT if status == RunStatus.TIMED_OUT else FailureOrigin.UNKNOWN)
        )
        row.fallback_result = RunFallback.select(
            FallbackDecision(
                kind=row.kind,
                status=status,
                origin=resolved_origin,
                business_id=row.business_id,
                bundle=row.bundle,
                bundle_digest=row.bundle_digest,
                maximum_bytes=self.settings.payload_max_bytes,
            )
        )
        if status == RunStatus.TIMED_OUT:
            truncation = {
                key: value
                for key, value in (row.error or {}).items()
                if key in {"trace_truncated", "omitted_nodes"}
            }
            row.error = {"code": "DEADLINE_EXCEEDED", "message": "运行超过总截止时间", **truncation}
            row.result = None
        await self._finish_attempt(session, row, status, now)
        row.status = status
        row.completed_at = now
        row.attempt_token = None
        row.lease_until = None
        record_audit(
            session,
            await self._actor(session, row),
            AuditEvent(
                action="run.terminal",
                resource_id=row.uid,
                payload={
                    "status": status,
                    "attempt": row.attempt,
                    "bundle_digest": row.bundle_digest,
                    "request_trace_id": row.request_trace_id,
                },
            ),
        )
        from agent_platform.modules.deliveries.intent import DeliveryIntentService

        await DeliveryIntentService.stage(session, row, now)
        return RunMetricBuilder.terminal(row)

    @staticmethod
    def visible_condition(
        actor: Actor, *, allow_unbound_legacy: bool = True
    ) -> ColumnElement[bool]:
        """规则结果按租户共享；Agent 及其模拟/回放派生结果仅创建者可见。"""
        from agent_platform.modules.agents.models import AgentProfile, AgentRun, AgentThread
        from agent_platform.modules.agents.profile_access import AgentProfileAccess

        profile_visible = (
            select(AgentRun.run_id)
            .join(AgentThread, AgentRun.thread_id == AgentThread.id)
            .join(AgentProfile, AgentProfile.id == AgentThread.profile_id)
            .where(
                AgentRun.run_id == Run.id,
                func.lower(func.hex(AgentProfile.uid))
                == Run.agent_profile_ref,
                AgentThread.tenant_id == actor.tenant_id,
                AgentThread.actor_id == actor.internal_id,
                AgentProfileAccess.visible_condition(actor),
            )
            .exists()
        )
        # 无Profile事实的旧通用Agent记录保留原owner证据访问；已绑定记录绝不走此兼容分支。
        unbound_legacy = and_(
            ~select(AgentRun.run_id).where(AgentRun.run_id == Run.id).exists(),
            Run.agent_profile_ref.is_(None),
        )
        return and_(
            Run.tenant_id == actor.tenant_id,
            or_(
                Run.kind != "AGENT",
                profile_visible,
                unbound_legacy if allow_unbound_legacy else false(),
            ),
            or_(
                and_(Run.kind != "AGENT", Run.mode.not_in(["AGENT_SIMULATION", "AGENT_REPLAY"])),
                Run.actor_id == actor.internal_id,
            ),
        )

    async def get(self, run_id: str, actor: Actor) -> Run:
        """按统一可见范围读取；Agent 的消息/结果不能经通用入口跨同租户账号泄露。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(Run).where(
                    Run.uid == parse_public_uid(run_id), self.visible_condition(actor)
                )
            )
            if row is None:
                raise DomainError("NOT_FOUND", "运行不存在", 404)
            return row

    async def cancel(
        self,
        run_id: str,
        actor: Actor,
        *,
        transaction: AsyncSession | None = None,
        managed_chat_id: int | None = None,
        managed_application_id: int | None = None,
    ) -> Run:
        """先阻止后续有效提交，再由 Worker 尽力停止 I/O；不宣称源端立即停止。"""
        actor.require(Permission.EXECUTE)
        receipt = RunMetricReceipt()
        async with (nullcontext(transaction) if transaction is not None else self.database.sessions.begin()) as session:
            visible = self.visible_condition(actor, allow_unbound_legacy=False)
            if managed_chat_id is not None and transaction is not None:
                # 绑定失效时仅允许本人终止受托运行，不开放历史结果、恢复或新执行权限。
                from agent_platform.modules.bots.models import Bot, Chat, Turn

                if managed_application_id is None:
                    identity = Run.actor_id == actor.internal_id
                else:
                    # 仅供归档事务取消本人角色的应用任务。不能以管理员身份读取或继续应用运行。
                    from agent_platform.modules.applications.models import Application

                    actor.require(Permission.APPLICATIONS_MANAGE)
                    actor.require(Permission.EDIT)
                    identity = select(Application.id).where(
                        Application.id == managed_application_id,
                        Application.tenant_id == actor.tenant_id,
                        Application.service_identity_id == Run.actor_id,
                        Run.client_id == Run.actor_id,
                    ).exists()
                visible = and_(
                    Run.tenant_id == actor.tenant_id,
                    Run.kind == "AGENT",
                    identity,
                    select(Turn.id)
                    .join(Chat, Chat.id == Turn.chat_id)
                    .join(Bot, Bot.id == Chat.bot_id)
                    .where(
                        Turn.run_id == Run.id,
                        Turn.tenant_id == actor.tenant_id,
                        Chat.id == managed_chat_id,
                        Chat.last_run_id == Run.id,
                        Chat.application_id == managed_application_id,
                        Chat.tenant_id == actor.tenant_id,
                        Bot.owner_id == actor.internal_id,
                        Bot.tenant_id == actor.tenant_id,
                    )
                    .exists(),
                )
            row = await session.scalar(
                select(Run)
                .where(
                    Run.uid == parse_public_uid(run_id),
                    visible,
                )
                .with_for_update()
            )
            if row is None:
                raise DomainError("NOT_FOUND", "运行不存在", 404)
            if row.status not in TERMINAL_STATUSES:
                receipt = await self._terminal(
                    session, row, RunStatus.CANCELLED, await database_now(session)
                )
        if transaction is None:
            receipt.emit(self.metrics)
        elif receipt.observations:
            # 只在调用方的同一外层事务提交后计量，不把回滚或随后复用会话的提交算进来。
            from sqlalchemy.orm import Session

            outer = transaction.sync_session.get_transaction()

            def emit_after_commit(committed: Session) -> None:
                if committed.get_transaction() is outer and not committed.in_nested_transaction():
                    receipt.emit(self.metrics)

            event.listen(transaction.sync_session, "after_commit", emit_after_commit, once=True)
        return row

    async def pause(self, claim: RunClaim, payload: dict[str, Any], *, transaction: AsyncSession | None = None) -> None:
        """若传入事务则与任务卡一起提交。有效 Agent attempt 因人工中断进入等待，令牌立即失效，不依赖 SSE 事件。"""
        check_size(payload, self.settings.payload_max_bytes)
        async with (nullcontext(transaction) if transaction is not None else self.database.sessions.begin()) as session:
            row = await self.fenced(session, claim)
            if row.kind != "AGENT":
                raise DomainError("INVALID_STATE", "只有 Agent 可以等待人工确认", 409)
            await self._finish_attempt(
                session, row, RunStatus.WAITING_APPROVAL, await database_now(session)
            )
            row.status = RunStatus.WAITING_APPROVAL
            row.pause_payload = payload
            row.attempt_token = None
            row.lease_until = None
            record_audit(
                session,
                await self._actor(session, row),
                AuditEvent(
                    action="run.pause", resource_id=row.uid, payload={"attempt": row.attempt}
                ),
            )

    async def resume(self, run_id: str, actor: Actor, deadline_seconds: int | None) -> Run:
        """调用方须先确认旧 Agent writer 已结束，再恢复等待态并重置执行预算。"""
        async with self.database.sessions.begin() as session:
            return await self.resume_in_transaction(session, run_id, actor, deadline_seconds)

    async def resume_in_transaction(
        self, session: AsyncSession, run_id: str, actor: Actor, deadline_seconds: int | None
    ) -> Run:
        """与 thread/writer_stopped 检查共用调用方事务，不提交；不能恢复未证实死亡的运行。

        此内部用例不能直接绑定 HTTP/MCP 工具。Agent 会话服务必须先锁 thread 并
        验证旧 writer_stopped 与所需 review，再调用本方法，以保护 SDK checkpoint 单写入者。
        deadline_seconds=None仅代表固定Agent配置无限；有限值为已扣除活动耗时的剩余秒数。
        """
        actor.require(Permission.EXECUTE)
        if (
            deadline_seconds is not None
            and not 1 <= deadline_seconds <= RunLimits.MAX_DEADLINE_SECONDS
        ):
            raise DomainError("INVALID_DEADLINE", "恢复预算应在 1 到 86400 秒内")
        row = await session.scalar(
            select(Run)
            .where(
                Run.uid == parse_public_uid(run_id),
                self.visible_condition(actor, allow_unbound_legacy=False),
            )
            .with_for_update()
        )
        if row is None:
            raise DomainError("NOT_FOUND", "运行不存在", 404)
        if row.kind != "AGENT" or row.status != RunStatus.WAITING_APPROVAL:
            raise DomainError("INVALID_STATE", "运行不处于可恢复等待态", 409)
        now = await database_now(session)
        row.status = RunStatus.QUEUED
        access = await session.get(RunAccessContext, row.id)
        row.deadline = self._resume_deadline(
            now, deadline_seconds, access.deadline if access is not None else None
        )
        if access is not None and row.deadline is not None:
            access.deadline = row.deadline
        row.next_attempt_at = now
        row.last_dispatch_at = None
        row.dispatch_state = "PENDING"
        row.pause_payload = None
        record_audit(
            session,
            actor,
            AuditEvent(
                action="run.resume",
                resource_id=row.uid,
                payload={"attempt": row.attempt, "deadline_seconds": deadline_seconds},
            ),
        )
        await session.flush()
        return row

    async def dispatchable(self, limit: int = 100, *, kind: str = "RULE") -> list[str]:
        """也补投已发送但未领取消息；选择和标记同事务，失败等待下个重投窗口。"""
        receipts: list[RunMetricReceipt] = []
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            rows = (
                await session.scalars(
                    select(Run)
                    .where(
                        Run.kind == kind,
                        Run.status.in_([RunStatus.QUEUED, RunStatus.RETRY_WAIT]),
                        Run.next_attempt_at <= now,
                        or_(
                            Run.last_dispatch_at.is_(None),
                            Run.last_dispatch_at
                            <= now - timedelta(seconds=self.settings.dispatch_retry_seconds),
                        ),
                    )
                    .order_by(Run.next_attempt_at)
                    .limit(max(1, min(limit, 1000)))
                    .with_for_update(skip_locked=True)
                )
            ).all()
            identifiers = []
            for row in rows:
                if row.deadline is not None and row.deadline <= now:
                    receipts.append(await self._terminal(session, row, RunStatus.TIMED_OUT, now))
                else:
                    row.last_dispatch_at = now
                    row.dispatch_state = "SENT"
                    identifiers.append(row.uid)
        for receipt in receipts:
            receipt.emit(self.metrics)
        if identifiers and kind in RunKind:
            self.metrics.observe(
                Observation(
                    name=MetricName.DISPATCH_SELECTED,
                    labels=RunLabels(run_kind=RunKind(kind), outcome=Outcome.UNKNOWN),
                    value=len(identifiers),
                )
            )
        return identifiers

    @staticmethod
    async def _mark_agent_recovery(session: AsyncSession, row: Run) -> None:
        """只撤销运行写权限，保留 token 与会话锁供已停止的原执行者或人工恢复核验。"""
        row.status = RunStatus.RECOVERY_PENDING
        record_audit(
            session,
            await RunService._actor(session, row),
            AuditEvent(
                action="run.recovery_pending",
                resource_id=row.uid,
                payload={"attempt": row.attempt, "reason": "AGENT_LEASE_EXPIRED"},
            ),
        )

    async def recover_agent_in_transaction(
        self, session: AsyncSession, command: AgentRecoveryCommand, actor: Actor
    ) -> RunMetricReceipt:
        """仅运维服务在证明旧进程死亡后调用，宿主须持有 thread 锁并原子隔离 checkpoint。

        返回有限观测收据，外层拥有者成功commit后emit；重复终态返回空收据。
        不自行推断死亡，不提交事务；remaining_seconds 为已扣除历史活动耗时的预算。
        运维 actor 需 identity.manage，调用方负责绑定主机/PID/启动时间等死亡证明。
        """
        receipt = RunMetricReceipt()
        actor.require(Permission.IDENTITY_MANAGE)
        row = await session.scalar(
            select(Run)
            .where(
                Run.uid == parse_public_uid(command.run_id),
                Run.tenant_id == actor.tenant_id,
                Run.kind == "AGENT",
            )
            .with_for_update()
        )
        if row is None or row.attempt != command.expected_attempt:
            raise DomainError("RECOVERY_CONFLICT", "目标运行或 attempt 已改变", 409)
        if row.status in TERMINAL_STATUSES:
            if command.action == "terminate":
                return receipt
            raise DomainError("RECOVERY_CONFLICT", "终态运行不能恢复执行", 409)
        allowed = {RunStatus.RUNNING, RunStatus.RECOVERY_PENDING}
        if command.action == "terminate":
            allowed.add(RunStatus.WAITING_APPROVAL)
        if row.status not in allowed:
            raise DomainError("RECOVERY_CONFLICT", "目标运行不处于可恢复状态", 409)
        now = await database_now(session)
        if command.action == "terminate":
            receipt = await self._terminal(session, row, RunStatus.CANCELLED, now)
        else:
            if command.remaining_seconds is not None and command.remaining_seconds <= 0:
                raise DomainError("AGENT_TIME_BUDGET", "剩余活动预算不足，不能恢复", 409)
            await self._finish_attempt(session, row, "RECOVERED", now)
            row.status = RunStatus.QUEUED
            row.attempt_token = None
            row.lease_until = None
            row.dispatch_state = "PENDING"
            row.last_dispatch_at = None
            row.next_attempt_at = now
            access = await session.get(RunAccessContext, row.id)
            row.deadline = self._resume_deadline(
                now,
                command.remaining_seconds,
                access.deadline if access is not None else None,
            )
            if access is not None and row.deadline is not None:
                access.deadline = row.deadline
            row.pause_payload = None
            row.error = None
        record_audit(
            session,
            actor,
            AuditEvent(
                action="run.agent_recover",
                resource_id=row.uid,
                payload={
                    "action": command.action,
                    "attempt": row.attempt,
                    "remaining_seconds": command.remaining_seconds,
                },
            ),
        )
        await session.flush()
        return receipt

    async def mark_recovery_pending(self, limit: int = 100) -> int:
        """有界扫描过期 Agent；不认定旧 writer 死亡，不清除 thread 活动锁或自动重投。"""
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            budget = max(1, min(limit, 1000))
            base = (Run.kind == "AGENT", Run.status == RunStatus.RUNNING)
            expired = (Run.lease_until.is_(None), Run.lease_until <= now, Run.deadline <= now)
            candidates: set[int] = set()
            for condition in expired:
                candidates.update(await session.scalars(
                    select(Run.id).where(*base, condition).limit(budget)
                ))
            if not candidates:
                return 0
            # 首轮仅扫描索引，锁定主键时重验心跳、状态和截止，不能接管已续租任务。
            rows = (await session.scalars(
                select(Run).options(load_only(
                    Run.uid, Run.actor_id, Run.tenant_id, Run.attempt, Run.permissions
                )).where(Run.id.in_(candidates), *base, or_(*expired))
                .order_by(Run.id).limit(budget).with_for_update(skip_locked=True)
            )).all()
            for row in rows:
                await self._mark_agent_recovery(session, row)
            return len(rows)

    async def recover_due(self, limit: int = 100) -> int:
        """恢复规则过期租约；Agent 不允许靠超时判定旧进程死亡。"""
        receipts: list[RunMetricReceipt] = []
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            expired = (Run.kind != "AGENT", Run.status == RunStatus.RUNNING, Run.lease_until <= now)
            candidates = (await session.scalars(
                select(Run.id).where(*expired).limit(max(1, min(limit, 1000)))
            )).all()
            if not candidates:
                return 0
            rows = (await session.scalars(
                select(Run).options(load_only(
                    Run.deadline, Run.attempt, Run.max_attempts
                )).where(Run.id.in_(candidates), *expired).order_by(Run.id)
                .with_for_update(skip_locked=True)
            )).all()
            # 只有终态分支需要兜底和投递正文，批量加载避免逐行懒读取。
            terminal = [row.id for row in rows if (
                (row.deadline is not None and row.deadline <= now) or row.attempt >= row.max_attempts
            )]
            if terminal:
                (await session.scalars(select(Run).where(Run.id.in_(terminal)))).all()
            for row in rows:
                await self._finish_attempt(session, row, "LEASE_EXPIRED", now)
                if row.deadline is not None and row.deadline <= now:
                    receipts.append(await self._terminal(session, row, RunStatus.TIMED_OUT, now))
                elif row.attempt >= row.max_attempts:
                    row.error = {"code": "ATTEMPTS_EXHAUSTED", "message": "执行重试次数耗尽"}
                    receipts.append(
                        await self._terminal(
                            session, row, RunStatus.FAILED, now, origin=FailureOrigin.EXECUTION
                        )
                    )
                else:
                    row.status = RunStatus.RETRY_WAIT
                    row.attempt_token = None
                    row.lease_until = None
                    row.last_dispatch_at = None
                    row.dispatch_state = "PENDING"
                    row.next_attempt_at = now
        for receipt in receipts:
            receipt.emit(self.metrics)
        return len(rows)
