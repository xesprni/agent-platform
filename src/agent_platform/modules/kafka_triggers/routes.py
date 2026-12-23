"""独立策略分支接受与有界恢复；只编排既有 RunService，不执行外部 I/O。"""

import json
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox, KafkaMessageOperation
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.kafka_triggers.access import internal_actor, service_actor
from agent_platform.modules.kafka_triggers.contracts import KafkaTriggerLimits
from agent_platform.modules.kafka_triggers.models import (
    KafkaMessageRoute,
    KafkaRouteAttempt,
    KafkaTrigger,
    KafkaTriggerRevision,
)
from agent_platform.modules.messages.contracts import (
    MessageAction,
    MessageLimits,
    OperationStatus,
    StorageStatus,
)
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEvidence
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import (
    EvaluationCommand,
    KafkaEvaluationCommand,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.service import KafkaEvaluationFailure, RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class KafkaRouteService:
    """各分支短事务独立提交，某策略拒绝或暂时失败不回滚其他策略。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.messages = KafkaMessageService(database, settings)
        self.runs = RunService(database, settings)

    @staticmethod
    async def lock(
        session: AsyncSession, message_id: int, route_id: int | str, actor: Actor
    ) -> KafkaMessageRoute:
        """先锁消息再锁分支并刷新预读实体，不能沿用等待锁前的运行、次数或退避。"""
        route = await session.scalar(
            select(KafkaMessageRoute)
            .where(
                (
                    KafkaMessageRoute.id == route_id
                    if isinstance(route_id, int)
                    else KafkaMessageRoute.uid == parse_public_uid(route_id)
                ),
                KafkaMessageRoute.message_id == message_id,
                KafkaMessageRoute.tenant_id == actor.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if route is None:
            raise DomainError("MESSAGE_ROUTE_NOT_FOUND", "消息策略记录不存在", 404)
        return route

    @staticmethod
    def command(message: KafkaInbox, route: KafkaMessageRoute) -> EvaluationCommand:
        """固定策略决定场景，原文 scenario 不具路由权，其余业务字段继续严格校验。"""
        if message.storage_status != StorageStatus.AVAILABLE:
            raise DomainError("MESSAGE_PAYLOAD_UNAVAILABLE", "消息原文未完整保存，无法处理", 409)
        if (
            message.raw_value is None
            or message.message_max_bytes is None
            or len(message.raw_value) > message.message_max_bytes
        ):
            raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息为空或体积超限")
        try:
            raw = json.loads(message.raw_value)
            canonical_json(raw).encode("utf-8")
            if not isinstance(raw, dict):
                raise ValueError("评估请求必须是对象")
            return EvaluationCommand.model_validate({**raw, "scenario": route.scenario})
        except (ValueError, RecursionError):
            raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息不是有效评估请求") from None

    async def process_locked(
        self, session: AsyncSession, message: KafkaInbox, route: KafkaMessageRoute, actor: Actor
    ) -> Run | None:
        """在调用者锁定事务内接受一个固定分支；人工恢复传当前操作者身份。"""
        if route.run_id:
            return await session.scalar(
                select(Run).where(Run.id == route.run_id, Run.tenant_id == route.tenant_id)
            )
        route.submit_attempts += 1
        route.updated_at = await database_now(session)
        route.next_attempt_at = None
        run = None
        evidence = KafkaInputEvidence(trigger_revision=route.trigger_revision)
        try:
            if message.storage_status != StorageStatus.AVAILABLE:
                raise DomainError(
                    "MESSAGE_PAYLOAD_UNAVAILABLE", "消息原文未完整保存，无法处理", 409
                )
            if message.raw_value is None or message.message_max_bytes is None:
                raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息为空或体积超限")
            policy_uid = await session.scalar(
                select(Policy.uid).where(
                    Policy.id == route.policy_id, Policy.tenant_id == actor.tenant_id
                )
            )
            if policy_uid is None:
                raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
            source = (
                await session.execute(
                    select(KafkaTrigger.uid, KafkaTriggerRevision.definition)
                    .join(KafkaTriggerRevision, KafkaTriggerRevision.trigger_id == KafkaTrigger.id)
                    .where(
                        KafkaTrigger.id == route.trigger_id,
                        KafkaTrigger.tenant_id == actor.tenant_id,
                        KafkaTriggerRevision.tenant_id == actor.tenant_id,
                        KafkaTriggerRevision.revision == route.trigger_revision,
                    )
                )
            ).one_or_none()
            if source is None or source.definition.get("policy_id") != policy_uid:
                raise DomainError("KAFKA_MAPPING_SOURCE_UNAVAILABLE", "固定消息来源修订不存在", 409)
            raw_schema = source.definition.get("message_schema")
            fixed_schema = (
                JSON_OBJECT_ADAPTER.validate_python(raw_schema) if raw_schema is not None else None
            )
            run, evidence = await self.runs.accept_kafka_evaluation(
                session,
                KafkaEvaluationCommand(
                    policy_id=policy_uid,
                    scenario=route.scenario,
                    trigger_id=source.uid,
                    trigger_revision=route.trigger_revision,
                    source_schema=fixed_schema,
                    raw_value=message.raw_value,
                    message_max_bytes=message.message_max_bytes,
                    origin=RunOrigin(kind=RunSourceKind.KAFKA, message_id=message.uid),
                ),
                actor,
            )
            route.run_id = run.id
            route.status, route.error_code = InboxStatus.ACCEPTED, None
            session.add(
                KafkaMessageOperation(
                    tenant_id=route.tenant_id,
                    message_id=message.id,
                    route_id=route.id,
                    actor_id=actor.internal_id,
                    idempotency_key=f"initial:{route.uid}",
                    command_digest=message.payload_digest,
                    action=MessageAction.INITIAL,
                    status=OperationStatus.ACCEPTED,
                    run_id=run.id,
                )
            )
        except DomainError as error:
            if isinstance(error, KafkaEvaluationFailure):
                evidence = error.evidence
            route.error_code = error.code
            route.status = (
                InboxStatus.SUBMIT_RETRY_WAIT
                if error.code in KafkaMessageService.RETRYABLE_CODES or error.status_code >= 500
                else InboxStatus.REJECTED
            )
            if route.status == InboxStatus.SUBMIT_RETRY_WAIT:
                route.next_attempt_at = route.updated_at + timedelta(
                    seconds=MessageLimits.RETRY_SECONDS
                )
        session.add(
            KafkaRouteAttempt(
                tenant_id=route.tenant_id,
                message_id=message.id,
                route_id=route.id,
                actor_id=actor.internal_id,
                attempt=route.submit_attempts,
                status=route.status,
                error_code=route.error_code,
                input_evidence=evidence.model_dump(mode="json"),
            )
        )
        record_audit(
            session,
            actor,
            AuditEvent(
                action="kafka.route.submit",
                resource_id=route.uid,
                payload={
                    "message_id": message.uid,
                    "status": route.status,
                    "run_id": run.uid if run else None,
                    "error_code": route.error_code,
                    "attempt": route.submit_attempts,
                },
            ),
        )
        await session.flush()
        return run

    async def process(self, route_id: int, tenant_id: str) -> None:
        """后台单分支恢复，先锁消息以与人工操作保持顺序；撤权形成该分支拒绝事实。"""
        async with self.database.sessions.begin() as session:
            run = await self._process(session, route_id, tenant_id)
        if run is not None:
            self.database.wake_run(run.kind, run.uid)

    async def _process(self, session: AsyncSession, route_id: int, tenant_id: str) -> Run | None:
        initial = await session.scalar(
            select(KafkaMessageRoute).where(
                (
                    KafkaMessageRoute.id == route_id
                    if isinstance(route_id, int)
                    else KafkaMessageRoute.uid == parse_public_uid(route_id)
                ),
                KafkaMessageRoute.tenant_id == tenant_id,
            )
        )
        if initial is None:
            return None
        context = await internal_actor(session, initial.actor_id, tenant_id)
        message = await self.messages.lock(session, initial.message_id, context)
        route = await self.lock(session, message.id, route_id, context)
        if route.status in KafkaMessageService.TERMINAL_RECEIPTS:
            return None
        now = await database_now(session)
        if route.next_attempt_at is not None and route.next_attempt_at > now:
            return None
        if (
            route.submit_attempts >= self.settings.kafka_message_submit_max_attempts
            or (now - route.created_at).total_seconds()
            >= self.settings.kafka_message_submit_deadline_seconds
        ):
            route.status, route.error_code, route.next_attempt_at = (
                InboxStatus.REJECTED,
                MessageLimits.SUBMIT_EXHAUSTED,
                None,
            )
            route.updated_at = now
            record_audit(
                session,
                context,
                AuditEvent(
                    action="kafka.route.submit_exhausted",
                    resource_id=route.uid,
                    payload={
                        "message_id": message.uid,
                        "attempt": route.submit_attempts,
                        "error_code": route.error_code,
                    },
                ),
            )
            return None
        try:
            actor = await service_actor(session, route.actor_id, tenant_id, lock=True)
        except DomainError as error:
            route.status, route.error_code, route.next_attempt_at = (
                InboxStatus.REJECTED,
                error.code,
                None,
            )
            route.updated_at = now
            route.submit_attempts += 1
            session.add(
                KafkaRouteAttempt(
                    tenant_id=route.tenant_id,
                    message_id=message.id,
                    route_id=route.id,
                    actor_id=route.actor_id,
                    attempt=route.submit_attempts,
                    status=route.status,
                    error_code=route.error_code,
                )
            )
            record_audit(
                session,
                context,
                AuditEvent(
                    action="kafka.route.identity_rejected",
                    resource_id=route.uid,
                    payload={"message_id": message.uid, "error_code": route.error_code},
                ),
            )
            return None
        return await self.process_locked(session, message, route, actor)

    async def tick(self, *, limit: int = KafkaTriggerLimits.PAGE_SIZE) -> int:
        """扫描有界待提交任务；MySQL 是权威，确认 Kafka 后退出也不会丢失分支。"""
        if not 1 <= limit <= KafkaTriggerLimits.MAX_PAGE_SIZE:
            raise DomainError("INVALID_PAGE", "分支批量超出范围")
        processed = 0
        for _ in range(limit):
            # 选择和处理同一事务，避免释放扫描锁后多副本重复排队。锁不到父消息也跳过。
            async with self.database.sessions.begin() as session:
                now = await database_now(session)
                pending = (
                    await session.execute(
                        select(KafkaMessageRoute.id, KafkaMessageRoute.tenant_id)
                        .join(KafkaInbox, KafkaInbox.id == KafkaMessageRoute.message_id)
                        .where(
                            KafkaMessageRoute.status.in_(
                                [InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]
                            ),
                            or_(
                                KafkaMessageRoute.next_attempt_at.is_(None),
                                KafkaMessageRoute.next_attempt_at <= now,
                            ),
                        )
                        .order_by(KafkaMessageRoute.next_attempt_at, KafkaMessageRoute.id)
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    )
                ).one_or_none()
                if pending is None:
                    break
                run = await self._process(session, pending.id, pending.tenant_id)
            if run is not None:
                self.database.wake_run(run.kind, run.uid)
            processed += 1
        return processed
