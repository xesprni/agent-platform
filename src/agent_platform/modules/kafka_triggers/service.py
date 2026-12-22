"""触发器配置应用服务：显式 Topic/策略绑定、CAS 修订、身份与审计原子提交。"""

from __future__ import annotations

import builtins
from dataclasses import dataclass

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.kafka.consumer_health import KafkaConsumerHealth
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.contracts import (
    ConsumerRuntimeStatus,
    InitialPosition,
    KafkaTriggerLimits,
)
from agent_platform.modules.kafka_triggers.models import (
    KafkaMessageRoute,
    KafkaTopicSubscription,
    KafkaTrigger,
    KafkaTriggerRevision,
)
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    CreateTopicRoutesCommand,
    KafkaTriggerQuery,
    KafkaTriggerResponse,
    KafkaTriggerRevisionResponse,
    SetKafkaTriggerEnabledCommand,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.messages.schemas import MessagePage
from agent_platform.modules.policies.lifecycle import require_policy_available
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


@dataclass(frozen=True, kw_only=True)
class TriggerProjection:
    """同一次关联读取的具名投影，避免多层传递同组位置参数。"""

    trigger: KafkaTrigger
    subscription: KafkaTopicSubscription
    connection: Connection
    policy: Policy
    identity: Identity


class KafkaTriggerService:
    """配置变更与匹配共用订阅锁；所有修改只影响之后首次接入的消息。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    @staticmethod
    def _require_edit(actor: Actor, *, execute: bool = False) -> None:
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        if execute:
            actor.require(Permission.EXECUTE)

    @staticmethod
    def _identity(actor: Actor, prefix: str, identifier: str) -> Identity:
        return Identity(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            username=f"{prefix}-{identifier}",
            kind="service",
            enabled=True,
            permissions=sorted(
                actor.permissions & {Permission.READ, Permission.EXECUTE, Permission.DATA_READ}
            ),
        )

    @staticmethod
    async def _policy(
        session: AsyncSession, policy_id: str, actor: Actor, *, require_published: bool
    ) -> Policy:
        row = await session.scalar(
            select(Policy)
            .where(Policy.uid == parse_public_uid(policy_id), Policy.tenant_id == actor.tenant_id)
            .with_for_update()
        )
        if row is None:
            raise DomainError("POLICY_NOT_FOUND", "策略不存在", 404)
        require_policy_available(row)
        if require_published and row.active_version is None:
            raise DomainError("POLICY_NOT_PUBLISHED", "启用触发器需要已发布策略", 409)
        return row

    async def _subscription(
        self, session: AsyncSession, command: CreateKafkaTriggerCommand, actor: Actor
    ) -> KafkaTopicSubscription:
        connections = ConnectionService(session, self.settings)
        connection = await connections.get(command.connection_id, actor, lock=True)
        snapshot = await connections.snapshot(
            command.connection_id, command.connection_revision, actor
        )
        if snapshot.kind != "kafka":
            raise DomainError("KAFKA_CONNECTION_REQUIRED", "请选择 Kafka 数据连接", 409)
        await connections.resolve_credentials(snapshot, actor.tenant_id)
        row = await session.scalar(
            select(KafkaTopicSubscription)
            .where(
                KafkaTopicSubscription.tenant_id == actor.tenant_id,
                KafkaTopicSubscription.connection_id == connection.id,
                KafkaTopicSubscription.topic == command.topic,
            )
            .with_for_update()
        )
        if row is not None:
            if command.consumer_group is not None and command.consumer_group != row.consumer_group:
                raise DomainError("KAFKA_GROUP_FIXED", "既有 Topic 的消费组不可重置", 409)
            if row.connection_revision != command.connection_revision:
                raise DomainError(
                    "KAFKA_SUBSCRIPTION_REVISION_CONFLICT",
                    "该 Topic 已绑定其他连接修订，请使用共享订阅修订",
                    409,
                )
            if (
                command.initial_position is not None
                and command.initial_position != row.initial_position
            ):
                raise DomainError(
                    "KAFKA_POSITION_FIXED", "该 Topic 已有固定消费起点，不能通过新增策略重置", 409
                )
            return row
        if command.initial_position is None:
            raise DomainError(
                "KAFKA_INITIAL_POSITION_REQUIRED", "首次订阅该 Topic 必须选择消费起点"
            )
        identifier = new_id()
        identity = self._identity(actor, "kafka-source", identifier)
        session.add(identity)
        await session.flush()
        row = KafkaTopicSubscription(
            uid=identifier,
            tenant_id=actor.tenant_id,
            connection_id=connection.id,
            connection_revision=command.connection_revision,
            topic=command.topic,
            source_id=f"kafka:{identifier}",
            consumer_group=command.consumer_group
            or f"{KafkaTriggerLimits.GROUP_PREFIX}{identifier}",
            initial_position=command.initial_position,
            partition_offsets={},
            service_identity_id=identity.id,
            revision=1,
        )
        session.add(row)
        await session.flush()
        return row

    @staticmethod
    async def _check_capacity(
        session: AsyncSession, subscription_id: int, *, excluding: int | None = None
    ) -> None:
        query = (
            select(func.count())
            .select_from(KafkaTrigger)
            .where(KafkaTrigger.subscription_id == subscription_id)
        )
        if excluding:
            query = query.where(KafkaTrigger.id != excluding)
        count = await session.scalar(query)
        if (count or 0) >= KafkaTriggerLimits.MAX_ROUTES:
            raise DomainError("KAFKA_TRIGGER_LIMIT", "单 Topic 策略数量超过路由预算", 409)

    @staticmethod
    def _projection() -> Select[
        tuple[KafkaTrigger, KafkaTopicSubscription, Connection, Policy, Identity]
    ]:
        """一个查询取得公开关联，目录不逐行查询连接或策略名称。"""
        return (
            select(KafkaTrigger, KafkaTopicSubscription, Connection, Policy, Identity)
            .join(KafkaTopicSubscription, KafkaTopicSubscription.id == KafkaTrigger.subscription_id)
            .join(Connection, Connection.id == KafkaTopicSubscription.connection_id)
            .join(Policy, Policy.id == KafkaTrigger.policy_id)
            .join(Identity, Identity.id == KafkaTrigger.service_identity_id)
        )

    @staticmethod
    def _response(projection: TriggerProjection) -> KafkaTriggerResponse:
        """将具名关联投影转换为公开 DTO，不返回 ORM 或秘密。"""
        return KafkaTriggerResponse(
            id=projection.trigger.uid,
            name=projection.trigger.name,
            message_schema=projection.trigger.message_schema,
            routing_rule=projection.trigger.routing_rule,
            subscription_id=projection.subscription.uid,
            connection_id=projection.connection.uid,
            connection_name=projection.connection.name,
            connection_revision=projection.subscription.connection_revision,
            topic=projection.subscription.topic,
            policy_id=projection.policy.uid,
            policy_name=projection.policy.name,
            scenario=projection.policy.scenario,
            enabled=projection.trigger.enabled,
            revision=projection.trigger.revision,
            service_identity_id=projection.identity.uid,
            initial_position=InitialPosition(projection.subscription.initial_position),
            created_at=projection.trigger.created_at,
        )

    async def get(self, identifier: str, actor: Actor) -> KafkaTriggerResponse:
        """历史关联名称仍可读，读取不因来源停用或策略软删消失。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            result = (
                await session.execute(
                    self._projection().where(
                        KafkaTrigger.uid == parse_public_uid(identifier),
                        KafkaTrigger.tenant_id == actor.tenant_id,
                    )
                )
            ).one_or_none()
            if result is None:
                raise DomainError("KAFKA_TRIGGER_NOT_FOUND", "Kafka 触发器不存在", 404)
            trigger, subscription, connection, policy, identity = result
            return (
                await self._observed(
                    session,
                    [
                        TriggerProjection(
                            trigger=trigger,
                            subscription=subscription,
                            connection=connection,
                            policy=policy,
                            identity=identity,
                        )
                    ],
                    actor,
                )
            )[0]

    async def list(
        self, query: KafkaTriggerQuery, actor: Actor
    ) -> MessagePage[KafkaTriggerResponse]:
        """以租户为起点过滤后分页，稳定排序且 total 同源。"""
        actor.require(Permission.READ)
        conditions = [KafkaTrigger.tenant_id == actor.tenant_id]
        if query.policy_id:
            conditions.append(
                KafkaTrigger.policy_id.in_(
                    select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id))
                )
            )
        if query.connection_id:
            conditions.append(
                KafkaTopicSubscription.connection_id.in_(
                    select(Connection.id).where(
                        Connection.uid == parse_public_uid(query.connection_id)
                    )
                )
            )
        if query.topic:
            conditions.append(KafkaTopicSubscription.topic == query.topic)
        if query.enabled is not None:
            conditions.append(KafkaTrigger.enabled == query.enabled)
        async with self.database.sessions() as session:
            rows = (
                await session.execute(
                    self._projection()
                    .where(*conditions)
                    .order_by(KafkaTrigger.created_at.desc(), KafkaTrigger.id.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count())
                .select_from(KafkaTrigger)
                .join(
                    KafkaTopicSubscription,
                    KafkaTopicSubscription.id == KafkaTrigger.subscription_id,
                )
                .where(*conditions)
            )
            projections = [
                TriggerProjection(
                    trigger=trigger,
                    subscription=subscription,
                    connection=connection,
                    policy=policy,
                    identity=identity,
                )
                for trigger, subscription, connection, policy, identity in rows
            ]
            return MessagePage[KafkaTriggerResponse](
                items=await self._observed(session, projections, actor), total=total or 0
            )

    async def _observed(
        self, session: AsyncSession, projections: builtins.list[TriggerProjection], actor: Actor
    ) -> builtins.list[KafkaTriggerResponse]:
        """只为当前页批量统计；接收分支唯一约束保证同消息重试不重复计数。"""
        if not projections:
            return []
        counts = {
            identifier: count
            for identifier, count in (
                await session.execute(
                    select(KafkaMessageRoute.trigger_id, func.count())
                    .where(
                        KafkaMessageRoute.tenant_id == actor.tenant_id,
                        KafkaMessageRoute.trigger_id.in_([item.trigger.id for item in projections]),
                    )
                    .group_by(KafkaMessageRoute.trigger_id)
                )
            ).all()
        }
        health = KafkaConsumerHealth(self.settings.redis_url)
        try:
            statuses = await health.read_many(
                actor.tenant_id,
                list({(item.subscription.uid, item.subscription.revision) for item in projections}),
            )
        finally:
            await health.close()
        return [
            self._response(item).model_copy(
                update={
                    "consumed_messages": counts.get(item.trigger.id, 0),
                    "runtime_status": statuses.get(
                        (item.subscription.uid, item.subscription.revision),
                        ConsumerRuntimeStatus.UNKNOWN,
                    )
                    if item.trigger.enabled
                    else ConsumerRuntimeStatus.STOPPED,
                }
            )
            for item in projections
        ]

    async def _save_revision(
        self,
        session: AsyncSession,
        row: KafkaTrigger,
        subscription: KafkaTopicSubscription,
        actor: Actor,
        action: str,
    ) -> None:
        await session.flush()
        connection = await session.scalar(
            select(Connection).where(Connection.id == subscription.connection_id)
        )
        policy = await session.get(Policy, row.policy_id)
        identity = await session.get(Identity, row.service_identity_id)
        if connection is None or policy is None or identity is None:
            raise DomainError("KAFKA_BINDING_UNAVAILABLE", "触发器关联资源不可用", 409)
        definition = self._response(
            TriggerProjection(
                trigger=row,
                subscription=subscription,
                connection=connection,
                policy=policy,
                identity=identity,
            )
        ).model_dump(mode="json", exclude={"consumed_messages", "runtime_status"})
        session.add(
            KafkaTriggerRevision(
                tenant_id=row.tenant_id,
                trigger_id=row.id,
                revision=row.revision,
                definition=definition,
                content_digest=digest(definition),
            )
        )
        record_audit(
            session,
            actor,
            AuditEvent(
                action=action,
                resource_id=row.uid,
                payload={
                    "revision": row.revision,
                    "subscription_id": subscription.uid,
                    "policy_id": policy.uid,
                    "enabled": row.enabled,
                },
            ),
        )

    async def create(
        self, command: CreateKafkaTriggerCommand, actor: Actor
    ) -> KafkaTriggerResponse:
        """触发器、来源身份、配置修订与审计一起提交；重复绑定不产生第二次执行。"""
        self._require_edit(actor, execute=True)
        try:
            async with self.database.sessions.begin() as session:
                identifier = await self.create_in_transaction(session, command, actor)
        except IntegrityError as error:
            raise DomainError(
                "KAFKA_TRIGGER_CONFLICT", "该 Topic 与策略已有触发器，请使用原配置", 409
            ) from error
        return await self.get(identifier, actor)

    async def create_in_transaction(
        self, session: AsyncSession, command: CreateKafkaTriggerCommand, actor: Actor
    ) -> str:
        """单条与 Topic 批量创建共用同一事务内用例。"""
        self._require_edit(actor, execute=True)
        identifier = new_id()
        subscription = await self._subscription(session, command, actor)
        await self._check_capacity(session, subscription.id)
        policy = await self._policy(
            session, command.policy_id, actor, require_published=command.enabled
        )
        identity = self._identity(actor, "kafka-trigger", identifier)
        session.add(identity)
        await session.flush()
        row = KafkaTrigger(
            uid=identifier,
            tenant_id=actor.tenant_id,
            name=command.name,
            message_schema=command.message_schema,
            routing_rule=command.routing_rule.model_dump(mode="json")
            if command.routing_rule
            else None,
            subscription_id=subscription.id,
            policy_id=policy.id,
            enabled=command.enabled,
            revision=1,
            service_identity_id=identity.id,
        )
        session.add(row)
        await self._save_revision(session, row, subscription, actor, "kafka.trigger.create")
        return identifier

    async def create_topic_routes(
        self, command: CreateTopicRoutesCommand, actor: Actor
    ) -> MessagePage[KafkaTriggerResponse]:
        """多条规则全部成功才提交；固定锁顺序，冲突回滚全部来源身份与路由。"""
        self._require_edit(actor, execute=True)
        try:
            async with self.database.sessions.begin() as session:
                for route in sorted(command.routes, key=lambda route: route.policy_id):
                    await self.create_in_transaction(session, route, actor)
        except IntegrityError as error:
            raise DomainError(
                "KAFKA_TRIGGER_CONFLICT", "Topic 中存在相同 Workflow 路由，本次配置未提交", 409
            ) from error
        first = command.routes[0]
        return await self.list(
            KafkaTriggerQuery(connection_id=first.connection_id, topic=first.topic, limit=100),
            actor,
        )

    async def update(
        self, identifier: str, command: UpdateKafkaTriggerCommand, actor: Actor
    ) -> KafkaTriggerResponse:
        """先按顺序锁新旧连接/订阅，再 CAS 修改目标；旧分支保持原配置。"""
        self._require_edit(actor)
        current = await self.get(identifier, actor)
        values = {
            "name": current.name,
            "connection_id": current.connection_id,
            "connection_revision": current.connection_revision,
            "topic": current.topic,
            "policy_id": current.policy_id,
            "enabled": current.enabled,
            "message_schema": current.message_schema,
            "routing_rule": current.routing_rule,
        }
        values.update(command.model_dump(exclude_unset=True, exclude={"expected_revision"}))
        definition = CreateKafkaTriggerCommand.model_validate(values)
        try:
            async with self.database.sessions.begin() as session:
                connections = ConnectionService(session, self.settings)
                for connection_id in sorted({current.connection_id, definition.connection_id}):
                    await connections.get(connection_id, actor, lock=True)
                existing_sub = await session.scalar(
                    select(KafkaTopicSubscription.id).where(
                        KafkaTopicSubscription.tenant_id == actor.tenant_id,
                        KafkaTopicSubscription.connection_id.in_(
                            select(Connection.id).where(
                                Connection.uid == parse_public_uid(definition.connection_id)
                            )
                        ),
                        KafkaTopicSubscription.topic == definition.topic,
                    )
                )
                current_sub = await session.scalar(
                    select(KafkaTopicSubscription.id).where(
                        KafkaTopicSubscription.uid == parse_public_uid(current.subscription_id)
                    )
                )
                sub_ids = {current_sub} if current_sub is not None else set()
                if existing_sub:
                    sub_ids.add(existing_sub)
                await session.scalars(
                    select(KafkaTopicSubscription)
                    .where(KafkaTopicSubscription.id.in_(sorted(sub_ids)))
                    .order_by(KafkaTopicSubscription.id)
                    .with_for_update()
                )
                subscription = await self._subscription(session, definition, actor)
                row = await session.scalar(
                    select(KafkaTrigger)
                    .where(
                        KafkaTrigger.uid == parse_public_uid(identifier),
                        KafkaTrigger.tenant_id == actor.tenant_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if row is None or row.revision != command.expected_revision:
                    raise DomainError("REVISION_CONFLICT", "触发器已变化，请刷新后重试", 409)
                await self._check_capacity(session, subscription.id, excluding=row.id)
                policy = await self._policy(
                    session, definition.policy_id, actor, require_published=row.enabled
                )
                row.name, row.policy_id, row.subscription_id = (
                    definition.name,
                    policy.id,
                    subscription.id,
                )
                row.routing_rule = (
                    definition.routing_rule.model_dump(mode="json")
                    if definition.routing_rule
                    else None
                )
                row.message_schema = definition.message_schema
                row.revision += 1
                await self._save_revision(session, row, subscription, actor, "kafka.trigger.update")
        except IntegrityError as error:
            raise DomainError(
                "KAFKA_TRIGGER_CONFLICT", "目标 Topic 与策略已有触发器", 409
            ) from error
        return await self.get(identifier, actor)

    async def set_enabled(
        self, identifier: str, command: SetKafkaTriggerEnabledCommand, actor: Actor
    ) -> KafkaTriggerResponse:
        """启停在订阅锁内与接收串行；已接收任务不被撤销。"""
        self._require_edit(actor, execute=command.enabled)
        current = await self.get(identifier, actor)
        async with self.database.sessions.begin() as session:
            connections = ConnectionService(session, self.settings)
            await connections.get(current.connection_id, actor, lock=True)
            subscription = await session.scalar(
                select(KafkaTopicSubscription)
                .where(KafkaTopicSubscription.uid == parse_public_uid(current.subscription_id))
                .with_for_update()
            )
            row = await session.scalar(
                select(KafkaTrigger)
                .where(
                    KafkaTrigger.uid == parse_public_uid(identifier),
                    KafkaTrigger.tenant_id == actor.tenant_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if (
                row is None
                or subscription is None
                or row.revision != command.expected_revision
                or row.subscription_id != subscription.id
            ):
                raise DomainError("REVISION_CONFLICT", "触发器已变化，请刷新后重试", 409)
            if command.enabled:
                snapshot = await connections.snapshot(
                    current.connection_id, subscription.connection_revision, actor
                )
                await connections.resolve_credentials(snapshot, actor.tenant_id)
                await self._policy(session, current.policy_id, actor, require_published=True)
            row.enabled = command.enabled
            row.revision += 1
            await self._save_revision(session, row, subscription, actor, "kafka.trigger.enabled")
        return await self.get(identifier, actor)

    async def revisions(
        self, identifier: str, query: KafkaTriggerQuery, actor: Actor
    ) -> MessagePage[KafkaTriggerRevisionResponse]:
        """有界读取不可变修订，不从当前配置重建历史正文。"""
        await self.get(identifier, actor)
        conditions = [
            KafkaTriggerRevision.trigger_id.in_(
                select(KafkaTrigger.id).where(KafkaTrigger.uid == parse_public_uid(identifier))
            ),
            KafkaTriggerRevision.tenant_id == actor.tenant_id,
        ]
        async with self.database.sessions() as session:
            rows = (
                await session.scalars(
                    select(KafkaTriggerRevision)
                    .where(*conditions)
                    .order_by(KafkaTriggerRevision.revision.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaTriggerRevision).where(*conditions)
            )
            return MessagePage[KafkaTriggerRevisionResponse](
                items=[
                    KafkaTriggerRevisionResponse(
                        trigger_id=identifier,
                        revision=row.revision,
                        definition=row.definition,
                        content_digest=row.content_digest,
                        created_at=row.created_at,
                    )
                    for row in rows
                ],
                total=total or 0,
            )

    async def update_route_in_transaction(
        self,
        session: AsyncSession,
        row: KafkaTrigger,
        subscription: KafkaTopicSubscription,
        command: UpdateKafkaTriggerCommand,
        actor: Actor,
    ) -> None:
        """调用方已锁来源与路由；仅编辑同 Topic 的名称、目标、条件和 Schema。"""
        self._require_edit(actor)
        if row.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "路由已变化，请刷新后重试", 409)
        if command.policy_id is not None:
            policy = await self._policy(
                session, command.policy_id, actor, require_published=row.enabled
            )
            row.policy_id = policy.id
        if command.name is not None:
            row.name = command.name
        if "routing_rule" in command.model_fields_set:
            row.routing_rule = (
                command.routing_rule.model_dump(mode="json") if command.routing_rule else None
            )
        if "message_schema" in command.model_fields_set:
            row.message_schema = command.message_schema
        row.revision += 1
        await self._save_revision(session, row, subscription, actor, "kafka.trigger.update")
