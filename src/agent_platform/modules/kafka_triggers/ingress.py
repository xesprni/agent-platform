"""Kafka 接收前匹配触发器，单事务保存唯一原文与全部固定策略任务。"""

from sqlalchemy import func, select

from agent_platform.adapters.kafka.models import InboxStatus
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.kafka_triggers.access import (
    connection_snapshot,
    lock_subscription,
    service_actor,
)
from agent_platform.modules.kafka_triggers.contracts import (
    IngressReceipt,
    IngressStatus,
    KafkaTriggerLimits,
    ReceiveKafkaCommand,
)
from agent_platform.modules.kafka_triggers.message_routing import (
    MessageRouteMatcher,
    MessageRoutingRule,
)
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaTrigger
from agent_platform.modules.messages.contracts import MessageSource, ReceiveMessageCommand
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError


class KafkaIngressService:
    """外部拉取不在此发生；只有返回 STORED 时入口才可确认分区位置。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.messages = KafkaMessageService(database, settings)

    async def receive(self, command: ReceiveKafkaCommand) -> IngressReceipt:
        """最终检查、原文、命中集合和审计原子提交，重读不重新匹配新配置。"""
        async with self.database.sessions.begin() as session:
            subscription, connection = await lock_subscription(
                session, command.subscription_id, self.settings
            )
            if (
                subscription.revision != command.expected_revision
                or subscription.topic != command.record.topic
            ):
                return IngressReceipt(status=IngressStatus.NO_ROUTE)
            if not connection.enabled or connection.deleted_at is not None:
                return IngressReceipt(status=IngressStatus.NO_ROUTE)
            actor = await service_actor(
                session, subscription.service_identity_id, subscription.tenant_id, lock=True
            )
            _, generation = await connection_snapshot(session, self.settings, subscription, actor)
            if (
                command.expected_credential_generation is not None
                and generation != command.expected_credential_generation
            ):
                return IngressReceipt(status=IngressStatus.NO_ROUTE)
            source = MessageSource(
                source_id=subscription.source_id,
                allowed_scenarios=(),
                message_max_bytes=self.settings.kafka_message_max_bytes,
                storage_max_bytes=self.settings.kafka_message_storage_max_bytes,
                subscription_id=subscription.id,
            )
            existing = await session.scalar(
                self.messages.source_query(command.record, source, actor)
            )
            if existing is not None:
                self.messages.verify_record(existing, command.record, actor)
                count = await session.scalar(
                    select(func.count())
                    .select_from(KafkaMessageRoute)
                    .where(KafkaMessageRoute.message_id == existing.id)
                )
                if not count and existing.status == InboxStatus.IGNORED:
                    return IngressReceipt(
                        status=IngressStatus.FILTERED, message_id=existing.uid, route_count=0
                    )
                if not count:
                    raise DomainError(
                        "KAFKA_ROUTING_INCOMPLETE", "该来源消息缺少完整处理任务，不能确认位置", 409
                    )
                return IngressReceipt(
                    status=IngressStatus.STORED, message_id=existing.uid, route_count=count
                )
            candidates = (
                await session.execute(
                    select(KafkaTrigger, Policy.scenario)
                    .join(
                        Policy,
                        (Policy.id == KafkaTrigger.policy_id)
                        & (Policy.tenant_id == subscription.tenant_id),
                    )
                    .where(
                        KafkaTrigger.subscription_id == subscription.id,
                        KafkaTrigger.tenant_id == subscription.tenant_id,
                        KafkaTrigger.enabled.is_(True),
                    )
                    .order_by(KafkaTrigger.id)
                    .limit(KafkaTriggerLimits.MAX_ROUTES + 1)
                    .with_for_update()
                )
            ).all()
            if not candidates:
                return IngressReceipt(status=IngressStatus.NO_ROUTE)
            if len(candidates) > KafkaTriggerLimits.MAX_ROUTES:
                raise DomainError("KAFKA_TRIGGER_LIMIT", "Topic 命中策略超过预算，接收未提交", 409)
            # 无条件路由保留旧协议；有条件路由只解释一次有界原始 JSON。
            try:
                value = MessageRouteMatcher.parse(
                    command.record.value, self.settings.kafka_message_max_bytes
                )
                valid_json = True
            except (ValueError, UnicodeError, RecursionError):
                value, valid_json = None, False
            matches = [
                (trigger, scenario)
                for trigger, scenario in candidates
                if trigger.routing_rule is None
                or (
                    valid_json
                    and MessageRouteMatcher.matches(
                        value, MessageRoutingRule.model_validate(trigger.routing_rule)
                    )
                )
            ]
            message = await self.messages.receive_locked(
                session, ReceiveMessageCommand(record=command.record, source=source), actor
            )
            if not matches:
                message.status = InboxStatus.IGNORED
                message.error_code = "KAFKA_NO_MATCHING_ROUTE"
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="kafka.message.filtered",
                        resource_id=message.uid,
                        payload={
                            "subscription_id": subscription.uid,
                            "subscription_revision": subscription.revision,
                        },
                    ),
                )
                await session.flush()
                return IngressReceipt(
                    status=IngressStatus.FILTERED, message_id=message.uid, route_count=0
                )
            now = await database_now(session)
            for trigger, scenario in matches:
                session.add(
                    KafkaMessageRoute(
                        uid=new_id(),
                        tenant_id=subscription.tenant_id,
                        message_id=message.id,
                        trigger_id=trigger.id,
                        trigger_name=trigger.name,
                        trigger_revision=trigger.revision,
                        policy_id=trigger.policy_id,
                        scenario=scenario,
                        actor_id=trigger.service_identity_id,
                        status=InboxStatus.RECEIVED,
                        submit_attempts=0,
                        next_attempt_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="kafka.message.capture",
                    resource_id=message.uid,
                    payload={
                        "subscription_id": subscription.uid,
                        "subscription_revision": subscription.revision,
                        "route_count": len(matches),
                    },
                ),
            )
            await session.flush()
            return IngressReceipt(
                status=IngressStatus.STORED, message_id=message.uid, route_count=len(matches)
            )
