"""稳定 Topic 订阅的目录、实时配置与首次分区位置；不创建 broker 客户端。"""

from types import MappingProxyType

from sqlalchemy import exists, func, select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.access import (
    connection_snapshot,
    identity_actor,
    lock_subscription,
    service_actor,
)
from agent_platform.modules.kafka_triggers.contracts import (
    InitializePositionsCommand,
    InitialPosition,
    KafkaTriggerLimits,
    SubscriptionRuntime,
    SubscriptionScanPage,
)
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription, KafkaTrigger
from agent_platform.modules.kafka_triggers.schemas import (
    KafkaSubscriptionResponse,
    KafkaTriggerQuery,
    UpdateKafkaSubscriptionCommand,
)
from agent_platform.modules.messages.schemas import MessagePage
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError


class KafkaSubscriptionService:
    """订阅级修订与初始化竞争都在锁内收敛；保存的位置不因重启重算。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def list_enabled(
        self, *, after_id: str | None = None, limit: int = KafkaTriggerLimits.PAGE_SIZE
    ) -> SubscriptionScanPage:
        """有界扫描候选页，失效配置不阻塞其他来源，空结果仍保留候选续扫游标。"""
        if not 1 <= limit <= KafkaTriggerLimits.MAX_PAGE_SIZE:
            raise DomainError("INVALID_PAGE", "订阅批量超出范围")
        query = (
            select(KafkaTopicSubscription, Connection, ConnectionRevision, Identity)
            .join(
                Connection,
                (Connection.id == KafkaTopicSubscription.connection_id)
                & (Connection.tenant_id == KafkaTopicSubscription.tenant_id),
            )
            .join(
                ConnectionRevision,
                (ConnectionRevision.connection_id == Connection.id)
                & (ConnectionRevision.revision == KafkaTopicSubscription.connection_revision)
                & (ConnectionRevision.tenant_id == KafkaTopicSubscription.tenant_id),
            )
            .join(
                Identity,
                (Identity.id == KafkaTopicSubscription.service_identity_id)
                & (Identity.tenant_id == KafkaTopicSubscription.tenant_id),
            )
            .where(
                exists(
                    select(KafkaTrigger.id).where(
                        KafkaTrigger.subscription_id == KafkaTopicSubscription.id,
                        KafkaTrigger.enabled.is_(True),
                    )
                )
            )
        )
        if after_id:
            cursor = (
                select(KafkaTopicSubscription.id)
                .where(KafkaTopicSubscription.uid == parse_public_uid(after_id))
                .scalar_subquery()
            )
            query = query.where(KafkaTopicSubscription.id > cursor)
        async with self.database.sessions() as session:
            rows = (
                await session.execute(query.order_by(KafkaTopicSubscription.id).limit(limit))
            ).all()
        result = []
        for row, connection, revision, identity in rows:
            try:
                if not connection.enabled or connection.deleted_at is not None:
                    continue
                actor = await identity_actor(session, identity)
                if (
                    connection.credential_revisions is not None
                    and row.connection_revision not in connection.credential_revisions
                ):
                    continue
                snapshot = ConnectionSnapshot(
                    id=connection.uid,
                    revision=revision.revision,
                    kind=connection.kind,
                    config=revision.config,
                    secret_ref=connection.uid,
                )
                if snapshot.kind != "kafka":
                    continue
                result.append(
                    SubscriptionRuntime(
                        id=row.uid,
                        tenant_id=row.tenant_id,
                        revision=row.revision,
                        topic=row.topic,
                        source_id=row.source_id,
                        consumer_group=row.consumer_group,
                        initial_position=InitialPosition(row.initial_position),
                        connection=snapshot,
                        credential_generation=connection.credential_generation,
                        actor=actor,
                        partition_offsets=MappingProxyType(
                            {int(key): value for key, value in row.partition_offsets.items()}
                        ),
                    )
                )
            except (DomainError, ValueError):
                continue
        return SubscriptionScanPage(
            items=tuple(result), next_cursor=rows[-1][0].uid if len(rows) == limit else None
        )

    async def runtime(
        self, subscription_id: str, *, expected_revision: int | None = None
    ) -> SubscriptionRuntime | None:
        """每轮重验连接、身份、启用触发器和秘密代次；无可用范围返回 None。"""
        async with self.database.sessions() as session:
            row = await session.scalar(
                select(KafkaTopicSubscription).where(
                    KafkaTopicSubscription.uid == parse_public_uid(subscription_id)
                )
            )
            if row is None:
                return None
            if expected_revision is not None and row.revision != expected_revision:
                raise DomainError("REVISION_CONFLICT", "Kafka 订阅已变化", 409)
            enabled = await session.scalar(
                select(KafkaTrigger.id)
                .where(KafkaTrigger.subscription_id == row.id, KafkaTrigger.enabled.is_(True))
                .limit(1)
            )
            if enabled is None:
                return None
            actor = await service_actor(session, row.service_identity_id, row.tenant_id)
            snapshot, generation = await connection_snapshot(session, self.settings, row, actor)
            return SubscriptionRuntime(
                id=row.uid,
                tenant_id=row.tenant_id,
                revision=row.revision,
                topic=row.topic,
                source_id=row.source_id,
                consumer_group=row.consumer_group,
                initial_position=InitialPosition(row.initial_position),
                connection=snapshot,
                credential_generation=generation,
                actor=actor,
                partition_offsets=MappingProxyType(
                    {int(key): value for key, value in row.partition_offsets.items()}
                ),
            )

    async def initialize_positions(self, command: InitializePositionsCommand) -> dict[int, int]:
        """只填首次缺失分区；旧实例的修订/凭据代次不能写入新起点。"""
        if len(command.positions) > KafkaTriggerLimits.MAX_PARTITIONS or any(
            isinstance(key, bool)
            or not isinstance(key, int)
            or key < 0
            or isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
            for key, value in command.positions.items()
        ):
            raise DomainError("INVALID_KAFKA_POSITION", "分区位置超出数量或非负整数范围")
        async with self.database.sessions.begin() as session:
            row, connection = await lock_subscription(
                session, command.subscription_id, self.settings
            )
            actor = await service_actor(session, row.service_identity_id, row.tenant_id, lock=True)
            _, generation = await connection_snapshot(session, self.settings, row, actor)
            if row.revision != command.expected_revision or (
                command.expected_credential_generation is not None
                and command.expected_credential_generation != generation
            ):
                raise DomainError("REVISION_CONFLICT", "Kafka 订阅或凭据已变化", 409)
            enabled = await session.scalar(
                select(KafkaTrigger.id)
                .where(KafkaTrigger.subscription_id == row.id, KafkaTrigger.enabled.is_(True))
                .limit(1)
            )
            if enabled is None:
                raise DomainError("KAFKA_SUBSCRIPTION_INACTIVE", "Kafka 订阅没有启用触发器", 409)
            positions = dict(row.partition_offsets)
            for partition, offset in command.positions.items():
                positions.setdefault(str(partition), offset)
            if len(positions) > KafkaTriggerLimits.MAX_PARTITIONS:
                raise DomainError("INVALID_KAFKA_POSITION", "分区数量超过保存预算")
            row.partition_offsets = positions
            return {int(key): value for key, value in positions.items()}

    async def list(
        self, query: KafkaTriggerQuery, actor: Actor
    ) -> MessagePage[KafkaSubscriptionResponse]:
        """公开订阅目录联表读取名称与启用计数，不加载凭据。"""
        actor.require(Permission.READ)
        conditions = [KafkaTopicSubscription.tenant_id == actor.tenant_id]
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
        enabled_count = (
            select(func.count())
            .select_from(KafkaTrigger)
            .where(
                KafkaTrigger.subscription_id == KafkaTopicSubscription.id,
                KafkaTrigger.enabled.is_(True),
            )
            .scalar_subquery()
        )
        async with self.database.sessions() as session:
            rows = (
                await session.execute(
                    select(KafkaTopicSubscription, Connection.name, Connection.uid, enabled_count)
                    .join(Connection, Connection.id == KafkaTopicSubscription.connection_id)
                    .where(*conditions)
                    .order_by(KafkaTopicSubscription.id)
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaTopicSubscription).where(*conditions)
            )
            items = [
                KafkaSubscriptionResponse(
                    id=row.uid,
                    connection_id=connection_uid,
                    connection_name=name,
                    connection_revision=row.connection_revision,
                    topic=row.topic,
                    source_id=row.source_id,
                    consumer_group=row.consumer_group,
                    initial_position=InitialPosition(row.initial_position),
                    revision=row.revision,
                    initialized_partitions=len(row.partition_offsets),
                    enabled_triggers=count,
                    created_at=row.created_at,
                )
                for row, name, connection_uid, count in rows
            ]
            return MessagePage[KafkaSubscriptionResponse](items=items, total=total or 0)

    async def update(
        self, identifier: str, command: UpdateKafkaSubscriptionCommand, actor: Actor
    ) -> KafkaSubscriptionResponse:
        """共享修订只允许停用后切换；不重置源身份、组或位置。"""
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        async with self.database.sessions.begin() as session:
            row, connection = await lock_subscription(
                session, identifier, self.settings, tenant_id=actor.tenant_id
            )
            if row.revision != command.expected_revision:
                raise DomainError("REVISION_CONFLICT", "订阅已变化", 409)
            enabled = await session.scalar(
                select(KafkaTrigger.id)
                .where(KafkaTrigger.subscription_id == row.id, KafkaTrigger.enabled.is_(True))
                .limit(1)
            )
            if enabled is not None:
                raise DomainError("KAFKA_SUBSCRIPTION_BUSY", "请先停用该 Topic 的全部触发器", 409)
            snapshot = await ConnectionService(session, self.settings).snapshot(
                connection.uid, command.connection_revision, actor
            )
            if snapshot.kind != "kafka":
                raise DomainError("KAFKA_CONNECTION_REQUIRED", "必须使用 Kafka 连接", 409)
            connections = ConnectionService(session, self.settings)
            previous = await connections.snapshot(connection.uid, row.connection_revision, actor)
            if set(previous.config.kafka_bootstrap_servers) != set(
                snapshot.config.kafka_bootstrap_servers
            ):
                raise DomainError(
                    "KAFKA_SOURCE_IDENTITY_CHANGE",
                    "Broker 地址变化请新建数据源，不能重用原消息坐标",
                    409,
                )
            await connections.resolve_credentials(snapshot, actor.tenant_id)
            row.connection_revision = command.connection_revision
            row.revision += 1
            name = (await ConnectionService(session, self.settings).get(connection.uid, actor)).name
            record_audit(
                session,
                actor,
                AuditEvent(
                    action="kafka.subscription.update",
                    resource_id=row.uid,
                    payload={
                        "revision": row.revision,
                        "connection_revision": row.connection_revision,
                    },
                ),
            )
            return KafkaSubscriptionResponse(
                id=row.uid,
                connection_id=connection.uid,
                connection_name=name,
                connection_revision=row.connection_revision,
                topic=row.topic,
                source_id=row.source_id,
                consumer_group=row.consumer_group,
                initial_position=InitialPosition(row.initial_position),
                revision=row.revision,
                initialized_partitions=len(row.partition_offsets),
                enabled_triggers=0,
                created_at=row.created_at,
            )
