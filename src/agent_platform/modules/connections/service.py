"""连接管理应用服务；凭据解析时重新检查租户、停用和固定快照。"""

import asyncio
import builtins
import json
from dataclasses import dataclass
from typing import Any, Final, Literal

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid, revision_pairs
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.directory import (
    ConnectionDirectoryQuery,
    ConnectionDirectoryReader,
)
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.connections.probe import probe_connection
from agent_platform.modules.connections.schemas import (
    ConnectionLifecycleLimits,
    ConnectionValidationCodes,
    CreateConnectionCommand,
    CredentialInput,
    DeleteConnectionCommand,
    ReviseConnectionCommand,
    RotateCredentialCommand,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.network import resolve_trusted_ca_file


@dataclass(frozen=True, kw_only=True)
class ConnectionSnapshotKey:
    """选择权威公开快照，不承载租户、凭据或任意地址。"""

    connection_id: str
    revision: int


class ConnectionSnapshotLimits:
    """批量快照读取有界，超过数量时不分批隐式放大请求。"""

    MAX_BATCH_SIZE: Final = 100


class ConnectionService:
    """一个连接行锁串行化 revision/凭据代次；公开响应永远不含 ciphertext。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.cipher = Fernet(settings.credential_key.get_secret_value().encode())

    async def get(self, connection_id: str, actor: Actor, *, lock: bool = False) -> Connection:
        """取得本租户连接，调用方按用途检查具体能力。"""
        query = select(Connection).where(
            Connection.uid == parse_public_uid(connection_id),
            Connection.tenant_id == actor.tenant_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
        return row

    def _encrypt(self, credential: CredentialInput | None) -> str | None:
        return (
            self.cipher.encrypt(canonical_json(credential.model_dump()).encode()).decode()
            if credential
            else None
        )

    @staticmethod
    def _credential_endpoint(kind: str, config: ConnectionConfig) -> tuple[object, ...]:
        """Return only the remote identity a stored credential is bound to.

        Pool sizing and timeout changes do not move a credential to another
        server. Host, port, database, HTTP origin, and the Kafka broker/auth
        protocol do. Keeping this comparison explicit avoids silently sending
        an existing secret to a newly supplied endpoint during a revise.
        """
        if kind == "http":
            return (kind, config.base_url, config.tls, config.ca_file)
        if kind == "kafka":
            return (
                kind,
                tuple(sorted(config.kafka_bootstrap_servers)),
                config.kafka_security_protocol,
                config.kafka_sasl_mechanism,
                config.tls,
                config.ca_file,
            )
        return (kind, config.host, config.port, config.database, config.tls, config.ca_file)

    async def create(self, command: CreateConnectionCommand, actor: Actor) -> dict[str, Any]:
        """仅登记经校验的配置，不在事务内等待外部连接测试。"""
        identifier = await self.create_in_transaction(command, actor)
        await self.session.commit()
        return await self.describe(identifier, actor)

    async def create_in_transaction(
        self, command: CreateConnectionCommand, actor: Actor, *, identifier: str | None = None
    ) -> str:
        """复用凭据加密与审计，供包含连接登记的上层原子用例使用；不提交事务。"""
        actor.require(Permission.CONNECTION_MANAGE)
        identifier = str(parse_public_uid(identifier)) if identifier else new_id()
        try:
            resolve_trusted_ca_file(command.config.ca_file, self.settings.trusted_ca_dir)
        except ValueError as error:
            raise DomainError("INVALID_CA_FILE", str(error), 422) from error
        snapshot = ConnectionSnapshot(
            id=identifier,
            revision=1,
            kind=command.kind,
            config=command.config,
            secret_ref=identifier,
        )
        row = Connection(
            uid=identifier,
            tenant_id=actor.tenant_id,
            name=command.name,
            kind=command.kind,
            credential_ciphertext=self._encrypt(command.credential),
        )
        self.session.add(row)
        await self.session.flush()
        self.session.add(
            ConnectionRevision(
                tenant_id=actor.tenant_id,
                connection_id=row.id,
                revision=1,
                config=snapshot.config.model_dump(mode="json"),
            )
        )
        record_audit(
            self.session, actor, AuditEvent(action="connection.create", resource_id=identifier)
        )
        await self.session.flush()
        return identifier

    async def snapshot(self, connection_id: str, revision: int, actor: Actor) -> ConnectionSnapshot:
        """返回服务端权威快照，引用 secret_ref 而非明文。"""
        row = await self.get(connection_id, actor)
        if row.deleted_at is not None:
            raise DomainError("CONNECTION_DELETED", "连接已软删除，历史修订仅供审计", 409)
        if not row.enabled:
            raise DomainError("CONNECTION_DISABLED", "连接已停用", 409)
        version = await self.session.scalar(
            select(ConnectionRevision).where(
                ConnectionRevision.connection_id == row.id, ConnectionRevision.revision == revision
            )
        )
        if version is None:
            raise DomainError("CONNECTION_REVISION_NOT_FOUND", "连接版本不存在", 404)
        return ConnectionSnapshot.model_validate(
            {
                "id": row.uid,
                "revision": revision,
                "kind": row.kind,
                "config": version.config,
                "secret_ref": row.uid,
            }
        )

    async def snapshots(
        self, keys: tuple[ConnectionSnapshotKey, ...], actor: Actor
    ) -> tuple[ConnectionSnapshot, ...]:
        """一次有界ORM查询解析固定快照，维持单项snapshot的租户/状态/修订规则。

        只投影公开状态和指定修订配置，不读取秘密；输出顺序与输入一致。
        缺失修订不回退latest，停用或软删拒绝；不提交事务或探测源端。
        """
        actor.require(Permission.READ)
        if len(keys) > ConnectionSnapshotLimits.MAX_BATCH_SIZE or any(
            not key.connection_id or len(key.connection_id) > 36 or key.revision < 1 for key in keys
        ):
            raise DomainError("INVALID_CONNECTION_SELECTION", "固定连接选择超出数量或字段预算")
        if not keys:
            return ()
        pairs = {(parse_public_uid(key.connection_id), key.revision) for key in keys}
        ids = {parse_public_uid(key.connection_id) for key in keys}
        records = await self.session.execute(
            select(
                Connection.uid,
                Connection.kind,
                Connection.enabled,
                Connection.deleted_at,
                ConnectionRevision.revision,
                ConnectionRevision.config,
            )
            .outerjoin(
                ConnectionRevision,
                (ConnectionRevision.connection_id == Connection.id)
                & revision_pairs(Connection.uid, ConnectionRevision.revision, pairs),
            )
            .where(Connection.tenant_id == actor.tenant_id, Connection.uid.in_(ids))
        )
        states: dict[str, tuple[str, bool, bool]] = {}
        revisions: dict[tuple[str, int], JsonObject] = {}
        for identifier, kind, enabled, deleted_at, revision, config in records:
            states[identifier] = (kind, enabled, deleted_at is not None)
            if revision is not None:
                revisions[(identifier, revision)] = {
                    "id": identifier,
                    "revision": revision,
                    "kind": kind,
                    "config": config,
                    "secret_ref": identifier,
                }
        result: list[ConnectionSnapshot] = []
        for key in keys:
            state = states.get(key.connection_id)
            if state is None:
                raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
            _, enabled, deleted = state
            if deleted:
                raise DomainError("CONNECTION_DELETED", "连接已软删除，历史修订仅供审计", 409)
            if not enabled:
                raise DomainError("CONNECTION_DISABLED", "连接已停用", 409)
            snapshot = revisions.get((key.connection_id, key.revision))
            if snapshot is None:
                raise DomainError("CONNECTION_REVISION_NOT_FOUND", "连接版本不存在", 404)
            result.append(ConnectionSnapshot.model_validate(snapshot))
        return tuple(result)

    async def describe(self, connection_id: str, actor: Actor) -> dict[str, Any]:
        """查看公开配置，包括固定引用和凭据是否配置，不返回秘密内容。"""
        actor.require(Permission.READ)
        row = await self.get(connection_id, actor)
        version = await self.session.scalar(
            select(ConnectionRevision).where(
                ConnectionRevision.connection_id == row.id,
                ConnectionRevision.revision == row.active_revision,
            )
        )
        return {
            "id": row.uid,
            "name": row.name,
            "kind": row.kind,
            "active_revision": row.active_revision,
            "revision": row.active_revision,
            "config": version.config if version else {},
            "secret_ref": row.uid,
            "credential_generation": row.credential_generation,
            "has_credential": row.credential_ciphertext is not None,
            "enabled": row.enabled,
            "deleted_at": row.deleted_at,
            "credential_revisions": row.credential_revisions,
        }

    async def list(
        self,
        actor: Actor,
        *,
        limit: int = 30,
        offset: int = 0,
        include_deleted: bool = False,
        category: Literal["database", "http"] | None = None,
    ) -> dict[str, Any]:
        """连接与当前版本一次 join 获取，避免分页列表的 N+1 查询。"""
        actor.require(Permission.READ)
        if not 1 <= limit <= 100 or offset < 0:
            raise DomainError("INVALID_PAGE", "分页参数超出范围")
        page = await ConnectionDirectoryReader(self.session).list(
            ConnectionDirectoryQuery(
                limit=limit, offset=offset, include_deleted=include_deleted, category=category
            ),
            actor,
        )
        return page.model_dump()

    async def _assert_independent_connection(self, row: Connection) -> None:
        """目标专属连接不可从通用连接入口变更，避免覆盖已接受运行的凭据。"""
        from agent_platform.modules.deliveries.destination_models import DeliveryDestinationVersion

        owned = await self.session.scalar(
            select(DeliveryDestinationVersion.id)
            .where(
                DeliveryDestinationVersion.connection_id == row.id,
                DeliveryDestinationVersion.tenant_id == row.tenant_id,
            )
            .limit(1)
        )
        if owned is not None:
            raise DomainError("DELIVERY_TARGET_MANAGED", "请在结果投递与通知中管理此目标", 409)

    @staticmethod
    def _assert_mutable(row: Connection) -> None:
        if row.deleted_at is not None:
            raise DomainError("CONNECTION_DELETED", "连接已软删除，仅可查看历史", 409)

    def _decrypt(self, row: Connection) -> CredentialInput:
        """解密仅在服务端执行，错误不向外暴露密文或库异常。"""
        try:
            return (
                CredentialInput.model_validate(
                    json.loads(self.cipher.decrypt(row.credential_ciphertext.encode()))
                )
                if row.credential_ciphertext
                else CredentialInput()
            )
        except (InvalidToken, ValueError):
            raise DomainError("CREDENTIAL_UNAVAILABLE", "凭据无法解密，请联系管理员", 503) from None

    async def _compatibility_snapshots(
        self,
        row: Connection,
        revisions: builtins.list[int],
        proposed: ConnectionSnapshot | None = None,
    ) -> builtins.list[ConnectionSnapshot]:
        """单次有界查询取得待探测的不可变快照；禁止默默验证 latest 代替请求版本。"""
        requested = set(revisions)
        if not requested or len(requested) > ConnectionLifecycleLimits.MAX_COMPATIBLE_REVISIONS:
            raise DomainError("INVALID_COMPATIBILITY_SCOPE", "一次最多验证100个明确修订")
        versions = (
            await self.session.scalars(
                select(ConnectionRevision).where(
                    ConnectionRevision.tenant_id == row.tenant_id,
                    ConnectionRevision.connection_id == row.id,
                    ConnectionRevision.revision.in_(requested),
                )
            )
        ).all()
        snapshots = {
            version.revision: ConnectionSnapshot(
                id=row.uid,
                revision=version.revision,
                kind=row.kind,
                config=version.config,
                secret_ref=row.uid,
            )
            for version in versions
        }
        if proposed is not None:
            snapshots[proposed.revision] = proposed
        if not requested.issubset(snapshots):
            raise DomainError("CONNECTION_REVISION_NOT_FOUND", "兼容范围包含不存在的修订", 404)
        return [snapshots[number] for number in sorted(requested)]

    async def _probe_compatibility(
        self, snapshots: builtins.list[ConnectionSnapshot], credential: CredentialInput
    ) -> None:
        """先结束读事务，所有探测共享20秒总预算；失败不会改动当前凭据。"""
        await self.session.rollback()
        try:
            async with asyncio.timeout(ConnectionLifecycleLimits.PROBE_DEADLINE_SECONDS):
                for snapshot in snapshots:
                    await probe_connection(
                        snapshot,
                        credential,
                        trusted_ca_dir=self.settings.trusted_ca_dir,
                        allowed_hosts=self.settings.outbound_host_allowlist,
                    )
        except TimeoutError:
            raise DomainError(
                "CREDENTIAL_PROBE_TIMEOUT", "凭据兼容性验证超出总时间预算", 504
            ) from None

    async def revise(
        self, connection_id: str, command: ReviseConnectionCommand, actor: Actor
    ) -> dict[str, Any]:
        """新配置不覆盖旧版本；新凭据明确验证兼容范围，探测后再次CAS。"""
        actor.require(Permission.CONNECTION_MANAGE)
        current = await self.get(connection_id, actor)
        await self._assert_independent_connection(current)
        self._assert_mutable(current)
        try:
            command.config.validate_kind(current.kind)
        except ValueError:
            raise DomainError(
                ConnectionValidationCodes.INVALID_CONFIG, "doris_version 仅适用于 Doris 连接"
            ) from None
        expected_generation = current.credential_generation
        if current.active_revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "连接已被修改", 409)
        proposed = ConnectionSnapshot(
            id=current.uid,
            revision=command.expected_revision + 1,
            kind=current.kind,
            config=command.config,
            secret_ref=current.uid,
        )
        current_revision = await self.session.scalar(
            select(ConnectionRevision).where(
                ConnectionRevision.tenant_id == current.tenant_id,
                ConnectionRevision.connection_id == current.id,
                ConnectionRevision.revision == current.active_revision,
            )
        )
        if current_revision is None:
            raise DomainError("CONNECTION_REVISION_NOT_FOUND", "连接版本不存在", 404)
        current_config = ConnectionConfig.model_validate(current_revision.config)
        endpoint_changed = self._credential_endpoint(
            current.kind, current_config
        ) != self._credential_endpoint(current.kind, proposed.config)
        if endpoint_changed and current.credential_ciphertext and command.credential is None:
            raise DomainError(
                "CREDENTIAL_REQUIRED",
                "修改有凭据连接的远端地址时必须重新提交凭据",
                422,
            )
        try:
            resolve_trusted_ca_file(command.config.ca_file, self.settings.trusted_ca_dir)
        except ValueError as error:
            raise DomainError("INVALID_CA_FILE", str(error), 422) from error
        compatible = current.credential_revisions
        if command.credential is not None:
            compatible = sorted(set(command.compatible_revisions or []) | {proposed.revision})
            snapshots = await self._compatibility_snapshots(current, compatible, proposed)
            await self._probe_compatibility(snapshots, command.credential)
        elif command.compatible_revisions is not None:
            raise DomainError("CREDENTIAL_REQUIRED", "变更兼容范围必须提交待验证的新凭据")
        elif compatible is not None:
            # 沿用已经验证的凭据时，必须对新地址/配置真实探测后才扩展验证清单。
            compatible = sorted(set(compatible) | {proposed.revision})
            if len(compatible) > ConnectionLifecycleLimits.MAX_COMPATIBLE_REVISIONS:
                raise DomainError(
                    "INVALID_COMPATIBILITY_SCOPE", "请显式轮换并选择需要保留的兼容修订"
                )
            credential = self._decrypt(current)
            await self._probe_compatibility([proposed], credential)
        row = await self.get(connection_id, actor, lock=True)
        await self._assert_independent_connection(row)
        self._assert_mutable(row)
        if (
            row.active_revision != command.expected_revision
            or row.credential_generation != expected_generation
        ):
            raise DomainError("REVISION_CONFLICT", "连接配置或凭据已被修改", 409)
        row.active_revision = proposed.revision
        self.session.add(
            ConnectionRevision(
                tenant_id=actor.tenant_id,
                connection_id=row.id,
                revision=row.active_revision,
                config=proposed.config.model_dump(mode="json"),
            )
        )
        if command.credential is not None:
            row.credential_ciphertext = self._encrypt(command.credential)
            row.credential_generation += 1
        row.credential_revisions = compatible
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="connection.revise",
                resource_id=row.uid,
                payload={"revision": row.active_revision, "credential_revisions": compatible},
            ),
        )
        await self.session.commit()
        return await self.describe(connection_id, actor)

    async def rotate(
        self, connection_id: str, command: RotateCredentialCommand, actor: Actor
    ) -> dict[str, Any]:
        """默认只验证当前修订；只有明确探测成功的历史修订可使用新凭据。"""
        actor.require(Permission.CONNECTION_MANAGE)
        current = await self.get(connection_id, actor)
        await self._assert_independent_connection(current)
        self._assert_mutable(current)
        expected_revision = current.active_revision
        compatible = sorted(set(command.compatible_revisions or []) | {expected_revision})
        snapshots = await self._compatibility_snapshots(current, compatible)
        await self._probe_compatibility(snapshots, command.credential)
        row = await self.get(connection_id, actor, lock=True)
        await self._assert_independent_connection(row)
        self._assert_mutable(row)
        if (
            row.credential_generation != command.expected_generation
            or row.active_revision != expected_revision
        ):
            raise DomainError("CREDENTIAL_CONFLICT", "凭据代次或当前修订已变化", 409)
        row.credential_ciphertext = self._encrypt(command.credential)
        row.credential_generation += 1
        row.credential_revisions = compatible
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="connection.rotate",
                resource_id=row.uid,
                payload={
                    "generation": row.credential_generation,
                    "credential_revisions": compatible,
                },
            ),
        )
        await self.session.commit()
        return await self.describe(connection_id, actor)

    async def set_enabled(self, connection_id: str, enabled: bool, actor: Actor) -> dict[str, Any]:
        """启停只影响新租约，已持有租约在排空期限内可正常完成，fencing保持不变。"""
        actor.require(Permission.CONNECTION_MANAGE)
        row = await self.get(connection_id, actor, lock=True)
        await self._assert_independent_connection(row)
        self._assert_mutable(row)
        row.enabled = enabled
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="connection.enable" if enabled else "connection.disable", resource_id=row.uid
            ),
        )
        await self.session.commit()
        return await self.describe(connection_id, actor)

    async def delete(
        self, connection_id: str, command: DeleteConnectionCommand, actor: Actor
    ) -> dict[str, Any]:
        """带修订CAS的软删除，保留历史引用与加密秘密，不允许重新启用。"""
        actor.require(Permission.CONNECTION_MANAGE)
        row = await self.get(connection_id, actor, lock=True)
        await self._assert_independent_connection(row)
        if row.active_revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "连接已被修改", 409)
        if row.deleted_at is None:
            row.enabled = False
            row.deleted_at = utcnow()
            record_audit(
                self.session,
                actor,
                AuditEvent(
                    action="connection.delete",
                    resource_id=row.uid,
                    payload={"reason": command.reason, "revision": row.active_revision},
                ),
            )
        await self.session.commit()
        return await self.describe(connection_id, actor)

    async def history(
        self, connection_id: str, actor: Actor, *, limit: int = 30, offset: int = 0
    ) -> dict[str, object]:
        """有界历史读取包含软删资源，不调用可执行 snapshot，永远不返回秘密。"""
        actor.require(Permission.READ)
        if not 1 <= limit <= 100 or offset < 0:
            raise DomainError("INVALID_PAGE", "分页参数超出范围")
        row = await self.get(connection_id, actor)
        predicate = (
            ConnectionRevision.tenant_id == actor.tenant_id,
            ConnectionRevision.connection_id == row.id,
        )
        versions = (
            await self.session.scalars(
                select(ConnectionRevision)
                .where(*predicate)
                .order_by(ConnectionRevision.revision.desc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count()).select_from(ConnectionRevision).where(*predicate)
        )
        return {
            "items": [
                {
                    "id": row.uid,
                    "revision": version.revision,
                    "kind": row.kind,
                    "config": version.config,
                    "secret_ref": row.uid,
                    "created_at": version.created_at,
                    "credential_verified": None
                    if row.credential_revisions is None
                    else version.revision in row.credential_revisions,
                }
                for version in versions
            ],
            "total": total or 0,
        }

    async def validate_snapshot(
        self, snapshot_data: dict[str, Any], actor: Actor
    ) -> ConnectionSnapshot:
        """拒绝伪造 host、secret_ref 或预算的包；规范化默认值后精确比较。"""
        supplied = ConnectionSnapshot.model_validate(snapshot_data)
        actual = await self.snapshot(supplied.id, supplied.revision, actor)
        if supplied != actual:
            raise DomainError("CONNECTION_SNAPSHOT_MISMATCH", "连接快照与登记版本不一致", 409)
        return actual

    async def resolve_credentials(
        self, snapshot: ConnectionSnapshot, tenant_id: str
    ) -> tuple[CredentialInput, int]:
        """仅供服务端 Adapter 使用；每次重新验证停用状态和租户，避免缓存绕过撤权。"""
        row = await self.session.scalar(
            select(Connection).where(
                Connection.uid == parse_public_uid(snapshot.id), Connection.tenant_id == tenant_id
            )
        )
        if row is None:
            raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
        if row.deleted_at is not None:
            raise DomainError("CONNECTION_DELETED", "连接已软删除", 409)
        if not row.enabled:
            raise DomainError("CONNECTION_DISABLED", "连接已停用", 409)
        version = await self.session.scalar(
            select(ConnectionRevision).where(
                ConnectionRevision.connection_id == row.id,
                ConnectionRevision.revision == snapshot.revision,
                ConnectionRevision.tenant_id == tenant_id,
            )
        )
        if version is None:
            raise DomainError("CONNECTION_REVISION_NOT_FOUND", "连接版本不存在", 404)
        actual = ConnectionSnapshot(
            id=row.uid,
            revision=version.revision,
            kind=row.kind,
            config=version.config,
            secret_ref=row.uid,
        )
        if actual != snapshot:
            raise DomainError("CONNECTION_SNAPSHOT_MISMATCH", "连接快照与登记版本不一致", 409)
        if (
            row.credential_revisions is not None
            and snapshot.revision not in row.credential_revisions
        ):
            raise DomainError(
                "CREDENTIAL_REVISION_UNVERIFIED",
                "当前凭据未验证此历史连接修订，请管理员显式选择兼容范围",
                409,
            )
        return self._decrypt(row), row.credential_generation
