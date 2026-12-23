"""结果 outbox：扫描不可变终态补齐事件，broker 确认后才标记已发送。"""

import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import exists, func, or_, select

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.identity import BridgeIdentity
from agent_platform.adapters.kafka.models import KafkaOutbox, OutboxStatus
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.modules.deliveries.result_event import KafkaOutboxMetadata, result_event_fields
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


@dataclass(frozen=True, kw_only=True)
class ResultDelivery:
    """只有持有同一 token 的投递者能写回确认；重复发送保留相同 event_id。"""

    outbox_id: int
    tenant_id: str
    run_id: str
    topic: str
    token: str
    payload: JsonObject


class KafkaResultService:
    """不修改 RunService；可补偿扫描保证提交成功后进程崩溃仍能产生结果事件。"""

    def __init__(self, database: Database, settings: Settings, kafka: KafkaSettings) -> None:
        self.database, self.settings, self.kafka = database, settings, kafka
        self.identity = BridgeIdentity(database, settings, kafka)
        self.destination_id = digest(
            {"brokers": sorted(kafka.bootstrap_servers), "topic": kafka.output_topic}
        )

    async def prepare(self) -> int:
        """只导出授权租户终态；默认进一步限制为桥接服务自己接受的请求。"""
        actor = await self.identity.actor(Permission.READ)
        if self.kafka.output_topic is None:
            raise DomainError("KAFKA_OUTPUT_DISABLED", "Kafka 结果 topic 未配置", 503)
        async with self.database.sessions.begin() as session:
            conditions = [
                Run.tenant_id == actor.tenant_id,
                Run.kind == "RULE",
                or_(
                    Run.bundle["outputs"].is_(None),
                    func.coalesce(func.json_length(Run.bundle["outputs"]), 0) == 0,
                ),
                Run.status.in_(TERMINAL_STATUSES),
                ~exists(
                    select(KafkaOutbox.id).where(
                        KafkaOutbox.run_id == Run.id,
                        KafkaOutbox.destination_id == self.destination_id,
                        KafkaOutbox.tenant_id == actor.tenant_id,
                    )
                ),
            ]
            if not self.kafka.publish_all_tenant_runs:
                conditions.append(Run.client_id == actor.internal_id)
            rows = (
                await session.scalars(
                    select(Run)
                    .where(*conditions)
                    .order_by(Run.completed_at)
                    .limit(self.kafka.batch_size)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            policy_uids = {
                identifier: uid
                for identifier, uid in (
                    await session.execute(
                        select(Policy.id, Policy.uid).where(
                            Policy.id.in_(
                                {row.policy_id for row in rows if row.policy_id is not None}
                            )
                        )
                    )
                ).all()
            }
            for row in rows:
                event_id = f"risk-result:{row.uid}"
                metadata: KafkaOutboxMetadata = {
                    "event_id": event_id,
                    "result_id": row.uid,
                    "run_id": row.uid,
                    "request_id": row.request_id,
                    "scenario": row.scenario,
                    "tenant_id": row.tenant_id,
                    "policy_id": policy_uids.get(row.policy_id),
                    "policy_version": row.policy_version,
                    "bundle_digest": row.bundle_digest,
                    "execution_status": row.status,
                    "error": row.error,
                    "completed_at": aware(row.completed_at).isoformat()
                    if row.completed_at
                    else None,
                }
                payload = JSON_OBJECT_ADAPTER.validate_python(
                    {
                        **result_event_fields(
                            bundle=row.bundle,
                            result=row.result,
                            fallback_result=row.fallback_result,
                        ),
                        **metadata,
                    }
                )
                check_size(payload, self.kafka.message_max_bytes)
                session.add(
                    KafkaOutbox(
                        tenant_id=actor.tenant_id,
                        destination_id=self.destination_id,
                        run_id=row.id,
                        event_id=event_id,
                        topic=self.kafka.output_topic,
                        payload=payload,
                    )
                )
            return len(rows)

    async def claim(self) -> list[ResultDelivery]:
        """每次只领取一条，避免顺序发送整批时后续事件的租约在排队中耗尽。"""
        actor = await self.identity.actor(Permission.READ)
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            query = (
                select(KafkaOutbox)
                .join(Run, Run.id == KafkaOutbox.run_id)
                .where(
                    KafkaOutbox.tenant_id == actor.tenant_id,
                    KafkaOutbox.destination_id == self.destination_id,
                    or_(
                        KafkaOutbox.status == OutboxStatus.PENDING,
                        (KafkaOutbox.status == OutboxStatus.SENDING)
                        & (KafkaOutbox.lease_until <= now),
                    ),
                )
            )
            if not self.kafka.publish_all_tenant_runs:
                query = query.where(Run.client_id == actor.internal_id)
            rows = (
                await session.scalars(
                    query.order_by(KafkaOutbox.created_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            deliveries = []
            for row in rows:
                row.status = OutboxStatus.SENDING
                row.token = secrets.token_hex(24)
                row.attempt += 1
                row.lease_until = now + timedelta(seconds=self.kafka.delivery_lease_seconds)
                deliveries.append(
                    ResultDelivery(
                        outbox_id=row.id,
                        tenant_id=row.tenant_id,
                        run_id=str(row.payload["run_id"]),
                        topic=row.topic,
                        token=row.token,
                        payload=row.payload,
                    )
                )
            return deliveries

    async def acknowledged(self, delivery: ResultDelivery) -> bool:
        """仅当前租约接收 broker ack；崩溃/超时会保留可重发事实而不猜测成功。"""
        actor = await self.identity.actor(Permission.READ)
        if actor.tenant_id != delivery.tenant_id:
            raise DomainError("KAFKA_SCOPE_CHANGED", "桥接服务租户已变化", 403)
        async with self.database.sessions.begin() as session:
            row = await session.scalar(
                select(KafkaOutbox)
                .where(
                    KafkaOutbox.id == delivery.outbox_id,
                    KafkaOutbox.tenant_id == actor.tenant_id,
                    KafkaOutbox.destination_id == self.destination_id,
                )
                .with_for_update()
            )
            now = await database_now(session)
            if (
                row is None
                or row.status != OutboxStatus.SENDING
                or row.token != delivery.token
                or row.lease_until is None
                or row.lease_until <= now
            ):
                return False
            row.status = OutboxStatus.SENT
            row.sent_at = now
            row.token = None
            row.lease_until = None
            return True
