"""逐消息先持久接收、后原子提交运行；消费重试与人工操作共用规则。"""

import base64
import json
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from agent_platform.adapters.kafka.models import (
    InboxStatus,
    KafkaInbox,
    KafkaMessageAttempt,
    KafkaMessageOperation,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.messages.contracts import (
    InputRecord,
    MessageAction,
    MessageLimits,
    MessageRoutingMode,
    MessageSource,
    OperationStatus,
    ReceiveMessageCommand,
    StorageStatus,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import EvaluationCommand, RunOrigin, RunSourceKind
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


class KafkaMessageService:
    """消息先于业务校验保存，事务内只执行 ORM 和有界本地计算。

    RECEIVED/SUBMIT_RETRY_WAIT 不允许消费入口提交 offset；重读同坐标恢复。
    原 run 和消息关联共事务，提交成功前退出由同一源坐标与请求键恢复。
    """

    RETRYABLE_CODES: Final = frozenset(
        {"POLICY_NOT_PUBLISHED", "VERSION_UNAVAILABLE", "SOURCE_UNAVAILABLE"}
    )
    TERMINAL_RECEIPTS: Final = frozenset({InboxStatus.ACCEPTED, InboxStatus.REJECTED})

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.runs = RunService(database, settings)

    @staticmethod
    def source_query(
        record: InputRecord, source: MessageSource, actor: Actor
    ) -> Select[tuple[KafkaInbox]]:
        """来源身份由可信入口提供，源坐标唯一键不依赖消息正文。"""
        return select(KafkaInbox).where(
            KafkaInbox.tenant_id == actor.tenant_id,
            KafkaInbox.source_id == source.source_id,
            KafkaInbox.topic == record.topic,
            KafkaInbox.partition == record.partition,
            KafkaInbox.offset == record.offset,
        )

    @staticmethod
    def verify_record(row: KafkaInbox, record: InputRecord, actor: Actor) -> None:
        """同源坐标必须保持身份及字节摘要一致，否则拒绝覆盖并报 KAFKA_SOURCE_CONFLICT。"""
        if (
            row.actor_id != actor.internal_id
            or row.payload_digest != record.payload_digest
            or (row.record_digest is not None and row.record_digest != record.record_digest)
        ):
            raise DomainError(
                "KAFKA_SOURCE_CONFLICT", "源坐标已绑定不同身份或内容，请检查 source_id", 409
            )

    async def receive(self, record: InputRecord, source: MessageSource, actor: Actor) -> str:
        """持久记录原始消息后返回 ID；数据库不可用时抛错且不能推进 offset。"""
        try:
            async with self.database.sessions.begin() as session:
                row = await self.receive_locked(
                    session, ReceiveMessageCommand(record=record, source=source), actor
                )
                return row.uid
        except IntegrityError:
            async with self.database.sessions() as session:
                existing = await session.scalar(self.source_query(record, source, actor))
                if existing is None:
                    raise
                self.verify_record(existing, record, actor)
                return existing.uid

    async def receive_locked(
        self, session: AsyncSession, command: ReceiveMessageCommand, actor: Actor
    ) -> KafkaInbox:
        """来源锁内登记原文。单条立即 flush，已批量判重时随整批 flush。

        批量路径只暂存新坐标，若确认期间并发命中唯一键，调用方须回滚整批并重读。
        """
        actor.require(Permission.EXECUTE)
        record, source = command.record, command.source
        if command.batch_time is not None:
            row = self.new_inbox(command, actor, command.batch_time)
            session.add(row)
            return row
        existing = await session.scalar(self.source_query(record, source, actor))
        if existing:
            self.verify_record(existing, record, actor)
            return existing
        row = self.new_inbox(command, actor, await database_now(session))
        session.add(row)
        await session.flush()
        return row

    @staticmethod
    def new_inbox(command: ReceiveMessageCommand, actor: Actor, now: datetime) -> KafkaInbox:
        """仅供已验证来源坐标和权限的事务批量组装；唯一键竞争必须回滚整个子批。"""
        actor.require(Permission.EXECUTE)
        record, source = command.record, command.source
        size = record.payload_size + record.metadata_size
        storable = (
            size <= source.storage_max_bytes
            and len(record.headers) <= MessageLimits.MAX_HEADERS
            and all(
                len(key.encode("utf-8")) <= MessageLimits.MAX_HEADER_KEY_BYTES
                for key, _ in record.headers
            )
        )
        return KafkaInbox(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            actor_id=actor.internal_id,
            source_id=source.source_id,
            subscription_id=source.subscription_id,
            routing_mode=MessageRoutingMode.TRIGGER
            if source.subscription_id
            else MessageRoutingMode.LEGACY,
            topic=record.topic,
            partition=record.partition,
            offset=record.offset,
            payload_digest=record.payload_digest,
            record_digest=record.record_digest,
            raw_value=record.value if storable else None,
            raw_key=record.key if storable else None,
            raw_headers=[
                {
                    "key": key,
                    "value_base64": base64.b64encode(value).decode("ascii")
                    if value is not None
                    else None,
                }
                for key, value in record.headers
            ]
            if storable
            else None,
            value_is_null=record.value is None,
            payload_size=record.payload_size,
            metadata_size=record.metadata_size,
            broker_timestamp=record.timestamp,
            storage_status=StorageStatus.AVAILABLE if storable else StorageStatus.TOO_LARGE,
            allowed_scenarios=list(source.allowed_scenarios),
            message_max_bytes=source.message_max_bytes,
            status=InboxStatus.RECEIVED,
            updated_at=now,
        )

    @staticmethod
    async def lock(session: AsyncSession, message_id: int | str, actor: Actor) -> KafkaInbox:
        """锁单条消息以串行化 broker 恢复与人工操作；只加载处理必需正文。"""
        row = await session.scalar(
            select(KafkaInbox)
            .options(
                undefer(KafkaInbox.raw_value),
                undefer(KafkaInbox.allowed_scenarios),
            )
            .where(
                (
                    KafkaInbox.id == message_id
                    if isinstance(message_id, int)
                    else KafkaInbox.uid == parse_public_uid(message_id)
                ),
                KafkaInbox.tenant_id == actor.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise DomainError("NOT_FOUND", "消息不存在", 404)
        return row

    async def process(self, message_id: int | str, actor: Actor) -> KafkaInbox:
        """有界恢复接收记录；暂时错误先提交状态，再由桥接入口决定不确认 offset。"""
        actor.require(Permission.EXECUTE)
        try:
            return await self._process_once(message_id, actor)
        except IntegrityError as error:
            # 不同分区可同时受理同一业务键。失败事务已回滚，重新锁消息并核对原运行摘要。
            if DatabaseErrors.code(error) not in DatabaseErrors.DUPLICATE:
                raise
            return await self._process_once(message_id, actor)

    async def _process_once(self, message_id: int | str, actor: Actor) -> KafkaInbox:
        async with self.database.sessions.begin() as session:
            row = await self.lock(session, message_id, actor)
            if row.routing_mode != MessageRoutingMode.LEGACY or row.subscription_id is not None:
                raise DomainError("MESSAGE_ROUTE_REQUIRED", "受管理消息必须指定策略分支处理", 409)
            if row.status in self.TERMINAL_RECEIPTS:
                return row
            now = await database_now(session)
            if row.next_attempt_at is not None and row.next_attempt_at > now:
                return row
            if (
                row.submit_attempts >= self.settings.kafka_message_submit_max_attempts
                or (now - row.created_at).total_seconds()
                >= self.settings.kafka_message_submit_deadline_seconds
            ):
                row.status = InboxStatus.REJECTED
                row.error_code = MessageLimits.SUBMIT_EXHAUSTED
                row.next_attempt_at = None
                row.updated_at = now
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="kafka.message.submit_exhausted",
                        resource_id=row.uid,
                        payload={"attempt": row.submit_attempts},
                    ),
                )
                return row
            await self.process_locked(session, row, actor)
            return row

    @staticmethod
    def command(row: KafkaInbox) -> EvaluationCommand:
        """仅使用完整原文，按接受时固定公开范围校验，拒绝超限和非法正文。"""
        if row.storage_status != StorageStatus.AVAILABLE:
            raise DomainError("MESSAGE_PAYLOAD_UNAVAILABLE", "消息原文未保存，无法重新处理", 409)
        if (
            row.raw_value is None
            or row.message_max_bytes is None
            or len(row.raw_value) > row.message_max_bytes
        ):
            raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息为空或体积超限")
        try:
            raw = json.loads(row.raw_value)
            # Python JSON 解码允许非有限数和孤立代理字符，但持久快照不允许。
            # 在消息边界拒绝，避免后续摘要失败使毒消息永久阻塞当前分区。
            canonical_json(raw).encode("utf-8")
            command = EvaluationCommand.model_validate(raw)
        except (ValueError, RecursionError):
            raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息不是有效评估请求") from None
        if row.allowed_scenarios is None or command.scenario not in row.allowed_scenarios:
            raise DomainError("SCENARIO_FORBIDDEN", "场景不属于此输入通道", 403)
        return command

    async def process_locked(
        self, session: AsyncSession, row: KafkaInbox, actor: Actor
    ) -> Run | None:
        """在已锁消息事务内接受原始 run，并记录本次有限提交证据。

        业务拒绝转为持久事实；数据库异常/取消继续抛出，由外层回滚。
        不把网络故障误记成永久拒绝。调用者负责统一提交。
        """
        if row.routing_mode != MessageRoutingMode.LEGACY or row.subscription_id is not None:
            raise DomainError("MESSAGE_ROUTE_REQUIRED", "受管理消息必须指定策略分支处理", 409)
        if row.run_id:
            return await session.scalar(
                select(Run).where(Run.id == row.run_id, Run.tenant_id == actor.tenant_id)
            )
        row.submit_attempts += 1
        row.updated_at = await database_now(session)
        row.next_attempt_at = None
        run = None
        try:
            command = self.command(row)
            row.scenario = command.scenario
            if row.policy_id is None:
                row.policy_id = await session.scalar(
                    select(Policy.id).where(
                        Policy.tenant_id == actor.tenant_id, Policy.scenario == command.scenario
                    )
                )
            run = await self.runs.accept_evaluation(
                session,
                command,
                actor,
                origin=RunOrigin(kind=RunSourceKind.KAFKA, message_id=row.uid),
            )
            row.run_id, row.policy_id = run.id, run.policy_id
            row.status, row.error_code = InboxStatus.ACCEPTED, None
            session.add(
                KafkaMessageOperation(
                    tenant_id=row.tenant_id,
                    message_id=row.id,
                    actor_id=actor.internal_id,
                    idempotency_key=f"initial:{row.uid}",
                    command_digest=row.payload_digest,
                    action=MessageAction.INITIAL,
                    status=OperationStatus.ACCEPTED,
                    run_id=run.id,
                )
            )
        except DomainError as error:
            row.error_code = error.code
            row.status = (
                InboxStatus.SUBMIT_RETRY_WAIT
                if error.code in self.RETRYABLE_CODES or error.status_code >= 500
                else InboxStatus.REJECTED
            )
            if row.status == InboxStatus.SUBMIT_RETRY_WAIT:
                row.next_attempt_at = row.updated_at + timedelta(
                    seconds=MessageLimits.RETRY_SECONDS
                )
        session.add(
            KafkaMessageAttempt(
                tenant_id=row.tenant_id,
                message_id=row.id,
                actor_id=actor.internal_id,
                attempt=row.submit_attempts,
                status=row.status,
                error_code=row.error_code,
            )
        )
        record_audit(
            session,
            actor,
            AuditEvent(
                action="kafka.message.submit",
                resource_id=row.uid,
                payload={
                    "status": row.status,
                    "run_id": run.uid if run else None,
                    "error_code": row.error_code,
                    "attempt": row.submit_attempts,
                },
            ),
        )
        await session.flush()
        return run
