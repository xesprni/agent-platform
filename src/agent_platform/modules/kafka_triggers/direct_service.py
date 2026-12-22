"""Kafka Topic 自包含配置用例；复用连接加密存储，不要求先登记数据库连接。"""

from pydantic import BaseModel
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError

from agent_platform.adapters.kafka.models import KafkaInbox
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.access import lock_subscription
from agent_platform.modules.kafka_triggers.contracts import InitialPosition
from agent_platform.modules.kafka_triggers.direct_schemas import (
    CreateDirectTopicCommand,
    DirectTopicConnectionResponse,
    UpdateDirectTopicCommand,
)
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription, KafkaTrigger
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    KafkaTriggerQuery,
    KafkaTriggerResponse,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.shared.contracts import DomainError


class DirectTopicConfigurationResponse(BaseModel):
    source: DirectTopicConnectionResponse
    routes: list[KafkaTriggerResponse]


class DirectKafkaTopicService:
    """创建/修改 Topic 与路由原子提交；配置读取不返回用户名、密码或密文。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings
        self.triggers = KafkaTriggerService(database, settings)

    async def source(self, subscription_id: str, actor: Actor) -> DirectTopicConnectionResponse:
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(KafkaTopicSubscription).where(
                    KafkaTopicSubscription.uid == parse_public_uid(subscription_id),
                    KafkaTopicSubscription.tenant_id == actor.tenant_id,
                )
            )
            if row is None:
                raise DomainError("KAFKA_SUBSCRIPTION_NOT_FOUND", "Topic 配置不存在", 404)
            connections = ConnectionService(session, self.settings)
            connection = await session.get(Connection, row.connection_id)
            if connection is None or connection.tenant_id != actor.tenant_id:
                raise DomainError("KAFKA_SUBSCRIPTION_NOT_FOUND", "Topic 配置不存在", 404)
            snapshot = await connections.snapshot(connection.uid, row.connection_revision, actor)
            count = await session.scalar(
                select(func.count())
                .select_from(KafkaTrigger)
                .where(
                    KafkaTrigger.subscription_id == row.id,
                    KafkaTrigger.tenant_id == actor.tenant_id,
                    KafkaTrigger.enabled.is_(True),
                )
            )
            consumed = await session.scalar(
                select(
                    exists().where(
                        KafkaInbox.subscription_id == row.id,
                        KafkaInbox.tenant_id == actor.tenant_id,
                    )
                )
            )
            return DirectTopicConnectionResponse(
                subscription_id=row.uid,
                subscription_revision=row.revision,
                connection_id=connection.uid,
                connection_revision=row.connection_revision,
                bootstrap_servers=snapshot.config.kafka_bootstrap_servers,
                security_protocol=snapshot.config.kafka_security_protocol,
                sasl_mechanism=snapshot.config.kafka_sasl_mechanism,
                topic=row.topic,
                consumer_group=row.consumer_group,
                initial_position=InitialPosition(row.initial_position),
                authentication_configured=connection.credential_ciphertext is not None,
                enabled_routes=count or 0,
                has_consumed=bool(row.partition_offsets) or bool(consumed),
            )

    async def configuration(
        self, subscription_id: str, actor: Actor
    ) -> DirectTopicConfigurationResponse:
        source = await self.source(subscription_id, actor)
        routes = await self.triggers.list(
            KafkaTriggerQuery(connection_id=source.connection_id, topic=source.topic, limit=100),
            actor,
        )
        return DirectTopicConfigurationResponse(source=source, routes=routes.items)

    async def by_operation(
        self, operation_id: str, actor: Actor
    ) -> DirectTopicConfigurationResponse:
        """创建结果未知时按原随机请求号只读核验，不再次登记连接或订阅。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            identifier = await session.scalar(
                select(KafkaTopicSubscription.uid)
                .join(Connection, Connection.id == KafkaTopicSubscription.connection_id)
                .where(
                    Connection.uid == parse_public_uid(operation_id),
                    Connection.tenant_id == actor.tenant_id,
                    KafkaTopicSubscription.tenant_id == actor.tenant_id,
                )
            )
        if identifier is None:
            raise DomainError(
                "KAFKA_TOPIC_OPERATION_NOT_FOUND", "创建结果尚未确认，请保留原请求核验", 404
            )
        return await self.configuration(identifier, actor)

    async def create(
        self, command: CreateDirectTopicCommand, actor: Actor
    ) -> DirectTopicConfigurationResponse:
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        actor.require(Permission.EXECUTE)
        try:
            async with self.database.sessions.begin() as session:
                connection_id = await ConnectionService(
                    session, self.settings
                ).create_in_transaction(
                    CreateConnectionCommand(
                        name=f"Kafka · {command.topic[:100]} · {command.operation_id}",
                        kind="kafka",
                        config=command.connection.config(),
                        credential=command.connection.credential,
                    ),
                    actor,
                    identifier=str(command.operation_id),
                )
                identifiers = []
                for route in sorted(command.routes, key=lambda item: item.policy_id):
                    identifiers.append(
                        await self.triggers.create_in_transaction(
                            session,
                            CreateKafkaTriggerCommand(
                                name=route.name,
                                connection_id=connection_id,
                                connection_revision=1,
                                topic=command.topic,
                                consumer_group=command.consumer_group,
                                initial_position=command.initial_position,
                                policy_id=route.policy_id,
                                routing_rule=route.routing_rule,
                                message_schema=command.message_schema,
                                enabled=command.enabled,
                            ),
                            actor,
                        )
                    )
        except IntegrityError as error:
            raise DomainError(
                "KAFKA_TOPIC_CONFLICT", "消费组或创建请求已存在，请核验原配置", 409
            ) from error
        trigger = await self.triggers.get(identifiers[0], actor)
        return await self.configuration(trigger.subscription_id, actor)

    async def update(
        self, route_id: str, command: UpdateDirectTopicCommand, actor: Actor
    ) -> DirectTopicConfigurationResponse:
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        current = await self.triggers.get(route_id, actor)
        try:
            async with self.database.sessions.begin() as session:
                row, connection = await lock_subscription(
                    session, current.subscription_id, self.settings, tenant_id=actor.tenant_id
                )
                if row.revision != command.expected_subscription_revision:
                    raise DomainError("REVISION_CONFLICT", "Topic 配置已变化，请刷新后重试", 409)
                if row.topic != command.topic or row.consumer_group != command.consumer_group:
                    raise DomainError(
                        "KAFKA_SOURCE_FIXED", "既有 Topic 和消费组不可修改，请新建 Topic 配置", 409
                    )
                connections = ConnectionService(session, self.settings)
                snapshot = await connections.snapshot(
                    connection.uid, row.connection_revision, actor
                )
                old = snapshot.config
                proposed = old.model_copy(
                    update={
                        "kafka_bootstrap_servers": command.connection.bootstrap_servers,
                        "kafka_security_protocol": command.connection.security_protocol,
                        "kafka_sasl_mechanism": command.connection.sasl_mechanism,
                    }
                )
                changed = (
                    old.kafka_bootstrap_servers != proposed.kafka_bootstrap_servers
                    or old.kafka_security_protocol != proposed.kafka_security_protocol
                    or old.kafka_sasl_mechanism != proposed.kafka_sasl_mechanism
                    or command.connection.credential is not None
                )
                if changed:
                    actor.require(Permission.CONNECTION_MANAGE)
                    active = await session.scalar(
                        select(func.count())
                        .select_from(KafkaTrigger)
                        .where(
                            KafkaTrigger.subscription_id == row.id, KafkaTrigger.enabled.is_(True)
                        )
                    )
                    if active:
                        raise DomainError(
                            "KAFKA_TOPIC_IN_USE",
                            "请先停止此 Topic 的全部路由，再修改连接或认证",
                            409,
                        )
                    consumed = await session.scalar(
                        select(exists().where(KafkaInbox.subscription_id == row.id))
                    )
                    if (
                        row.partition_offsets or consumed
                    ) and old.kafka_bootstrap_servers != proposed.kafka_bootstrap_servers:
                        raise DomainError(
                            "KAFKA_SOURCE_FIXED", "已有消费数据，变更集群地址请新建 Topic 配置", 409
                        )
                    credential = command.connection.credential
                    if proposed.kafka_security_protocol.startswith("SASL") and credential is None:
                        endpoint_changed = (
                            old.kafka_bootstrap_servers != proposed.kafka_bootstrap_servers
                            or old.kafka_security_protocol != proposed.kafka_security_protocol
                            or old.kafka_sasl_mechanism != proposed.kafka_sasl_mechanism
                        )
                        if endpoint_changed and connection.credential_ciphertext is not None:
                            raise DomainError(
                                "KAFKA_CREDENTIAL_REQUIRED",
                                "修改有凭据 Kafka 远端配置时必须重新填写用户名和密码",
                                422,
                            )
                        if (
                            not old.kafka_security_protocol.startswith("SASL")
                            or connection.credential_ciphertext is None
                        ):
                            raise DomainError(
                                "KAFKA_CREDENTIAL_REQUIRED", "请填写 SASL 用户名和密码", 422
                            )
                        credential, _ = await connections.resolve_credentials(
                            snapshot, actor.tenant_id
                        )
                    new_id = await connections.create_in_transaction(
                        CreateConnectionCommand(
                            name=f"Kafka · {row.topic[:100]} · {command.operation_id}",
                            kind="kafka",
                            config=proposed,
                            credential=credential,
                        ),
                        actor,
                        identifier=str(command.operation_id),
                    )
                    new_connection = await connections.get(new_id, actor)
                    row.connection_id = new_connection.id
                    row.connection_revision = 1
                    row.revision += 1
                    record_audit(
                        session,
                        actor,
                        AuditEvent(
                            action="kafka.topic.connection.update",
                            resource_id=row.uid,
                            payload={"revision": row.revision, "connection_id": new_id},
                        ),
                    )
                trigger = await session.scalar(
                    select(KafkaTrigger)
                    .where(
                        KafkaTrigger.uid == parse_public_uid(route_id),
                        KafkaTrigger.tenant_id == actor.tenant_id,
                        KafkaTrigger.subscription_id == row.id,
                    )
                    .with_for_update()
                )
                if trigger is None:
                    raise DomainError("KAFKA_TRIGGER_NOT_FOUND", "路由不存在", 404)
                await self.triggers.update_route_in_transaction(
                    session,
                    trigger,
                    row,
                    UpdateKafkaTriggerCommand(
                        expected_revision=command.expected_route_revision,
                        name=command.route.name,
                        policy_id=command.route.policy_id,
                        routing_rule=command.route.routing_rule,
                        message_schema=command.message_schema,
                    ),
                    actor,
                )
        except IntegrityError as error:
            raise DomainError(
                "KAFKA_TOPIC_CONFLICT", "Topic 路由或创建请求冲突，本次配置未提交", 409
            ) from error
        return await self.configuration(current.subscription_id, actor)
