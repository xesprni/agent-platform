"""Kafka 接收前匹配触发器，单事务保存唯一原文与全部固定策略任务。"""

from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only

from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox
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
    """外部拉取不在此发生。仅全部 STORED 或 FILTERED 后允许确认分区位置。"""

    MYSQL_DUPLICATE_KEY: Final = 1062

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.messages = KafkaMessageService(database, settings)

    async def receive(self, command: ReceiveKafkaCommand) -> IngressReceipt:
        """最终检查、原文、命中集合和审计原子提交，重读不重新匹配新配置。"""
        return (await self.receive_batch((command,)))[0]

    async def receive_batch(
        self, commands: tuple[ReceiveKafkaCommand, ...]
    ) -> tuple[IngressReceipt, ...]:
        """子批固定单订阅、单分区和凭据代次。锁内复核一次，任意错误整批回滚。"""
        if not commands or len(commands) > KafkaTriggerLimits.PARTITION_BATCH:
            raise DomainError("INVALID_BATCH", "接入子批大小超限")
        command = commands[0]
        offsets = [item.record.offset for item in commands]
        if offsets != sorted(set(offsets)) or any(
            item.subscription_id != command.subscription_id
            or item.expected_revision != command.expected_revision
            or item.expected_credential_generation != command.expected_credential_generation
            or item.record.topic != command.record.topic
            or item.record.partition != command.record.partition
            for item in commands
        ):
            raise DomainError("INVALID_BATCH", "接入子批来源或位点不一致")
        try:
            return await self._store(commands)
        except IntegrityError as error:
            # 共享锁允许并发接收同一坐标。唯一键失败已回滚全部子批，最多重读一次；
            # 再次核对来源摘要和原有分支，不补写新配置后新增的触发器。
            if not error.orig or not error.orig.args or error.orig.args[0] != self.MYSQL_DUPLICATE_KEY:
                raise
            return await self._store(commands)

    async def _store(
        self, commands: tuple[ReceiveKafkaCommand, ...]
    ) -> tuple[IngressReceipt, ...]:
        command = commands[0]
        offsets = [item.record.offset for item in commands]
        rejected = (IngressReceipt(status=IngressStatus.NO_ROUTE),) * len(commands)
        async with self.database.sessions.begin() as session:
            subscription, connection = await lock_subscription(
                session, command.subscription_id, self.settings, read=True
            )
            if (
                subscription.revision != command.expected_revision
                or subscription.topic != command.record.topic
            ):
                return rejected
            if not connection.enabled or connection.deleted_at is not None:
                return rejected
            actor = await service_actor(
                session, subscription.service_identity_id, subscription.tenant_id, lock=True
            )
            _, generation = await connection_snapshot(session, self.settings, subscription, actor)
            if (
                command.expected_credential_generation is not None
                and generation != command.expected_credential_generation
            ):
                return rejected
            source = MessageSource(
                source_id=subscription.source_id,
                allowed_scenarios=(),
                message_max_bytes=self.settings.kafka_message_max_bytes,
                storage_max_bytes=self.settings.kafka_message_storage_max_bytes,
                subscription_id=subscription.id,
            )
            previous = (
                await session.scalars(
                    select(KafkaInbox).options(load_only(
                        KafkaInbox.uid, KafkaInbox.offset, KafkaInbox.status, KafkaInbox.actor_id,
                        KafkaInbox.payload_digest, KafkaInbox.record_digest
                    )).where(
                        KafkaInbox.tenant_id == actor.tenant_id,
                        KafkaInbox.source_id == source.source_id,
                        KafkaInbox.topic == command.record.topic,
                        KafkaInbox.partition == command.record.partition,
                        KafkaInbox.offset.in_(offsets),
                    )
                )
            ).all()
            by_offset = {row.offset: row for row in previous}
            counts = (
                {
                    message_id: count
                    for message_id, count in (
                        await session.execute(
                            select(KafkaMessageRoute.message_id, func.count())
                            .where(KafkaMessageRoute.message_id.in_([row.id for row in previous]))
                            .group_by(KafkaMessageRoute.message_id)
                        )
                    ).all()
                }
                if previous
                else {}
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
                    .with_for_update(read=True)
                )
            ).all()
            if not candidates and len(previous) != len(commands):
                return rejected
            if len(candidates) > KafkaTriggerLimits.MAX_ROUTES:
                raise DomainError("KAFKA_TRIGGER_LIMIT", "Topic 命中策略超过预算，接收未提交", 409)
            now = await database_now(session)
            new_rows: dict[int, KafkaInbox] = {}
            for item in commands:
                if item.record.offset not in by_offset:
                    new_rows[item.record.offset] = await self.messages.receive_locked(
                        session, ReceiveMessageCommand(record=item.record, source=source, batch_time=now), actor
                    )
            await session.flush()
            results: list[IngressReceipt] = []
            for command in commands:
                existing = by_offset.get(command.record.offset)
                if existing is not None:
                    self.messages.verify_record(existing, command.record, actor)
                    count = counts.get(existing.id, 0)
                    if not count and existing.status != InboxStatus.IGNORED:
                        raise DomainError("KAFKA_ROUTING_INCOMPLETE", "来源消息缺少完整分支", 409)
                    results.append(
                        IngressReceipt(
                            status=IngressStatus.STORED if count else IngressStatus.FILTERED,
                            message_id=existing.uid,
                            route_count=count,
                        )
                    )
                    continue
                message = new_rows[command.record.offset]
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
                    results.append(
                        IngressReceipt(
                            status=IngressStatus.FILTERED, message_id=message.uid, route_count=0
                        )
                    )
                    continue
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
                results.append(
                    IngressReceipt(
                        status=IngressStatus.STORED,
                        message_id=message.uid,
                        route_count=len(matches),
                    )
                )
            return tuple(results)
