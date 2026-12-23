"""受管理接入共用的可信身份、订阅锁和固定连接读取，不执行外部 I/O。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError


async def internal_actor(session: AsyncSession, identity_id: int, tenant_id: str) -> Actor:
    """只为持久后台事实构造审计身份；撤权后的空权限不能重新用于执行。"""
    identity = await session.scalar(
        select(Identity).where(Identity.id == identity_id, Identity.tenant_id == tenant_id)
    )
    if identity is None:
        raise DomainError("KAFKA_IDENTITY_DISABLED", "Kafka 服务身份不存在", 403)
    return Actor(
        id=identity.uid,
        internal_id=identity.id,
        tenant_id=tenant_id,
        username=identity.username,
        kind="service",
        permissions=frozenset(),
    )


async def identity_actor(session: AsyncSession, identity: Identity) -> Actor:
    """从当前持久身份构造能力，关闭后不能沿用历史权限快照。"""
    if identity.kind != "service" or not identity.enabled:
        raise DomainError("KAFKA_IDENTITY_DISABLED", "Kafka 服务身份不可用", 403)
    actor = await AuthorizationReader(session).actor(identity)
    actor.require(Permission.EXECUTE)
    return actor


async def service_actor(
    session: AsyncSession, identifier: int, tenant_id: str, *, lock: bool = False
) -> Actor:
    """重读服务身份，必要时持锁至接受事务完成，以串行化权限撤销。"""
    query = select(Identity).where(Identity.id == identifier, Identity.tenant_id == tenant_id)
    if lock:
        query = query.with_for_update(read=True).execution_options(populate_existing=True)
    identity = await session.scalar(query)
    if identity is None:
        raise DomainError("KAFKA_IDENTITY_DISABLED", "Kafka 服务身份不存在", 403)
    return await identity_actor(session, identity)


async def lock_subscription(
    session: AsyncSession, identifier: str, settings: Settings, *, tenant_id: str | None = None, read: bool = False
) -> tuple[KafkaTopicSubscription, Connection]:
    """按连接→订阅顺序锁定，接收与连接停用/秘密轮换共享最终检查边界。"""
    query = select(KafkaTopicSubscription).where(
        KafkaTopicSubscription.uid == parse_public_uid(identifier)
    )
    if tenant_id is not None:
        query = query.where(KafkaTopicSubscription.tenant_id == tenant_id)
    initial = await session.scalar(query)
    if initial is None:
        raise DomainError("KAFKA_SUBSCRIPTION_NOT_FOUND", "Kafka 订阅不存在", 404)
    connection = await session.scalar(
        select(Connection)
        .where(Connection.id == initial.connection_id, Connection.tenant_id == initial.tenant_id)
        .with_for_update(read=read)
        .execution_options(populate_existing=True)
    )
    if connection is None:
        raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
    row = await session.scalar(query.with_for_update(read=read).execution_options(populate_existing=True))
    if row is None:
        raise DomainError("KAFKA_SUBSCRIPTION_NOT_FOUND", "Kafka 订阅不存在", 404)
    return row, connection


async def connection_snapshot(
    session: AsyncSession, settings: Settings, subscription: KafkaTopicSubscription, actor: Actor
) -> tuple[ConnectionSnapshot, int]:
    """解析权威公开修订并验证当前凭据兼容代次，秘密不返回给业务投影。"""
    service = ConnectionService(session, settings)
    connection_uid = await session.scalar(
        select(Connection.uid).where(
            Connection.id == subscription.connection_id, Connection.tenant_id == actor.tenant_id
        )
    )
    if connection_uid is None:
        raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
    snapshot = await service.snapshot(connection_uid, subscription.connection_revision, actor)
    if snapshot.kind != "kafka":
        raise DomainError("KAFKA_CONNECTION_REQUIRED", "触发器必须使用 Kafka 数据连接", 409)
    _, generation = await service.resolve_credentials(snapshot, actor.tenant_id)
    return snapshot, generation
