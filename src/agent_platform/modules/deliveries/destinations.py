"""投递目标独立 CRUD；新版本单独登记连接，旧认证和旧投递快照不可变。"""

from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.destination_models import (
    DeliveryDestination,
    DeliveryDestinationVersion,
)
from agent_platform.modules.deliveries.destination_schemas import (
    CreateDestinationCommand,
    DestinationConfiguration,
    DestinationKind,
    DestinationResponse,
    UpdateDestinationCommand,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class DeliveryDestinationService:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings

    @staticmethod
    def manage(actor: Actor) -> None:
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        actor.require(Permission.CONNECTION_MANAGE)

    @staticmethod
    async def row(
        session: AsyncSession, identifier: str, actor: Actor, *, lock: bool = False
    ) -> DeliveryDestination:
        query = select(DeliveryDestination).where(
            DeliveryDestination.uid == parse_public_uid(identifier),
            DeliveryDestination.tenant_id == actor.tenant_id,
        )
        if lock:
            query = query.with_for_update()
        row = await session.scalar(query)
        if row is None:
            raise DomainError("DESTINATION_NOT_FOUND", "投递目标不存在", 404)
        return row

    @staticmethod
    async def version(
        session: AsyncSession, row: DeliveryDestination
    ) -> DeliveryDestinationVersion:
        version = await session.scalar(
            select(DeliveryDestinationVersion).where(
                DeliveryDestinationVersion.destination_id == row.id,
                DeliveryDestinationVersion.version == row.active_version,
            )
        )
        if version is None:
            raise DomainError("DESTINATION_VERSION_UNAVAILABLE", "投递目标版本不可用", 409)
        return version

    @staticmethod
    async def response(session: AsyncSession, row: DeliveryDestination) -> DestinationResponse:
        version = await DeliveryDestinationService.version(session, row)
        credential = await session.scalar(
            select(Connection.credential_ciphertext.is_not(None)).where(
                Connection.id == version.connection_id
            )
        )
        return DestinationResponse(
            id=row.uid,
            name=row.name,
            description=row.description,
            kind=row.kind,
            enabled=row.enabled,
            revision=row.revision,
            active_version=row.active_version,
            configuration=version.config,
            authentication_configured=bool(credential),
            created_at=row.created_at,
            updated_at=row.updated_at,
            deleted_at=row.deleted_at,
        )

    async def get(self, identifier: str, actor: Actor) -> DestinationResponse:
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            return await self.response(session, await self.row(session, identifier, actor))

    async def list(
        self,
        actor: Actor,
        *,
        kind: DestinationKind | None,
        name: str | None,
        enabled: bool | None,
        show_deleted: bool,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        actor.require(Permission.READ)
        conditions = [DeliveryDestination.tenant_id == actor.tenant_id]
        if kind:
            conditions.append(DeliveryDestination.kind == kind)
        if name:
            conditions.append(DeliveryDestination.name.contains(name, autoescape=True))
        if enabled is not None:
            conditions.append(DeliveryDestination.enabled == enabled)
        if not show_deleted:
            conditions.append(DeliveryDestination.deleted_at.is_(None))
        async with self.database.sessions() as session:
            total = await session.scalar(
                select(func.count()).select_from(DeliveryDestination).where(*conditions)
            )
            rows = (
                await session.scalars(
                    select(DeliveryDestination)
                    .where(*conditions)
                    .order_by(DeliveryDestination.created_at.desc(), DeliveryDestination.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            # 目录通过关联查询批量投影，避免逐行读取凭据正文。
            if not rows:
                return {"items": [], "total": total or 0}
            versions = (
                await session.execute(
                    select(
                        DeliveryDestinationVersion, Connection.credential_ciphertext.is_not(None)
                    )
                    .join(Connection, Connection.id == DeliveryDestinationVersion.connection_id)
                    .join(
                        DeliveryDestination,
                        (DeliveryDestination.id == DeliveryDestinationVersion.destination_id)
                        & (
                            DeliveryDestination.active_version == DeliveryDestinationVersion.version
                        ),
                    )
                    .where(
                        DeliveryDestinationVersion.destination_id.in_([row.id for row in rows]),
                        DeliveryDestinationVersion.tenant_id == actor.tenant_id,
                        Connection.tenant_id == actor.tenant_id,
                    )
                )
            ).all()
            config = {
                (version.destination_id, version.version): (version.config, has_auth)
                for version, has_auth in versions
            }
            items = []
            for row in rows:
                public, has_auth = config[(row.id, row.active_version)]
                items.append(
                    DestinationResponse(
                        id=row.uid,
                        name=row.name,
                        description=row.description,
                        kind=row.kind,
                        enabled=row.enabled,
                        revision=row.revision,
                        active_version=row.active_version,
                        configuration=public,
                        authentication_configured=has_auth,
                        created_at=row.created_at,
                        updated_at=row.updated_at,
                        deleted_at=row.deleted_at,
                    )
                )
            return {"items": items, "total": total or 0}

    async def _configuration(
        self,
        session: AsyncSession,
        row: DeliveryDestination,
        config: DestinationConfiguration,
        actor: Actor,
        previous: DeliveryDestinationVersion | None,
        operation_id: str,
    ) -> None:
        connections = ConnectionService(session, self.settings)
        old_credential, old_public = None, previous.config if previous else {}
        if previous:
            connection = await session.get(Connection, previous.connection_id)
            if connection is None:
                raise DomainError("DESTINATION_CONNECTION_UNAVAILABLE", "目标连接不可用", 409)
            snapshot = await connections.snapshot(connection.uid, 1, actor)
            old_credential, _ = await connections.resolve_credentials(snapshot, actor.tenant_id)
            if not (
                old_credential.username
                or old_credential.password
                or old_credential.headers
            ):
                old_credential = None
        endpoint_changed = False
        if previous:
            if config.kind == "kafka":
                previous_kafka = old_public.get("kafka", {})
                raw_previous_servers = (
                    previous_kafka.get("bootstrap_servers")
                    if isinstance(previous_kafka, dict)
                    else None
                )
                previous_servers = (
                    tuple(item for item in raw_previous_servers if isinstance(item, str))
                    if isinstance(raw_previous_servers, list)
                    else ()
                )
                endpoint_changed = not isinstance(previous_kafka, dict) or (
                    tuple(sorted(previous_servers))
                    != tuple(sorted(config.kafka.bootstrap_servers if config.kafka else []))
                    or previous_kafka.get("security_protocol")
                    != (config.kafka.security_protocol if config.kafka else None)
                    or previous_kafka.get("sasl_mechanism")
                    != (config.kafka.sasl_mechanism if config.kafka else None)
                )
            else:
                endpoint_changed = old_public.get("url") != config.url
        public: dict[str, Any] = config.model_dump(mode="json", exclude={"auth", "kafka"})
        public["operation_id"] = operation_id
        credential = None
        if config.kind == "kafka":
            assert config.kafka is not None
            connection_config = config.kafka.config()
            credential = config.kafka.credential
            if config.kafka.security_protocol.startswith("SASL") and credential is None:
                # An endpoint or authentication-mode change cannot silently
                # carry the previous SASL secret to a different broker.
                if endpoint_changed:
                    raise DomainError(
                        "DESTINATION_AUTH_REQUIRED",
                        "修改有凭据 Kafka 远端配置时必须重新填写用户名和密码",
                        422,
                    )
                previous_kafka = old_public.get("kafka", {})
                if isinstance(previous_kafka, dict) and str(
                    previous_kafka.get("security_protocol", "")
                ).startswith("SASL"):
                    credential = old_credential
                if credential is None or not credential.username or not credential.password:
                    raise DomainError(
                        "DESTINATION_AUTH_REQUIRED", "请填写 Kafka SASL 用户名和密码", 422
                    )
            public["kafka"] = config.kafka.model_dump(mode="json", exclude={"credential"})
            public["auth_mode"] = (
                "sasl" if config.kafka.security_protocol.startswith("SASL") else "none"
            )
        else:
            endpoint = urlsplit(config.url or "")
            scheme = {"ws": "http", "wss": "https"}.get(endpoint.scheme, endpoint.scheme)
            connection_config = ConnectionConfig(
                base_url=urlunsplit((scheme, endpoint.netloc, "", "", ""))
            )
            if config.auth is None:
                if endpoint_changed and old_credential is not None:
                    raise DomainError(
                        "DESTINATION_AUTH_REQUIRED",
                        "修改有凭据目标的远端地址时必须重新填写认证信息",
                        422,
                    )
                credential = old_credential
                public["auth_mode"] = old_public.get("auth_mode", "none")
                public["auth_header"] = old_public.get("auth_header", "X-API-Key")
            else:
                auth = config.auth
                public["auth_mode"] = auth.mode
                public["auth_header"] = auth.header_name
                if auth.mode == "basic":
                    credential = CredentialInput(username=auth.username, password=auth.password)
                elif auth.mode == "bearer":
                    credential = CredentialInput(headers={"Authorization": f"Bearer {auth.token}"})
                elif auth.mode == "header":
                    credential = CredentialInput(headers={auth.header_name: auth.token})
        identifier = await connections.create_in_transaction(
            CreateConnectionCommand(
                name=f"delivery-{row.uid}-v{row.active_version}",
                kind="kafka" if config.kind == "kafka" else "http",
                config=connection_config,
                credential=credential,
            ),
            actor,
        )
        registered = await connections.get(identifier, actor)
        session.add(
            DeliveryDestinationVersion(
                tenant_id=actor.tenant_id,
                destination_id=row.id,
                version=row.active_version,
                connection_id=registered.id,
                config=JSON_OBJECT_ADAPTER.validate_python(public),
            )
        )
        await session.flush()

    async def create(self, command: CreateDestinationCommand, actor: Actor) -> DestinationResponse:
        self.manage(actor)
        try:
            async with self.database.sessions.begin() as session:
                row = DeliveryDestination(
                    uid=str(command.operation_id),
                    tenant_id=actor.tenant_id,
                    name=command.name,
                    description=command.description,
                    kind=command.configuration.kind,
                    enabled=command.enabled,
                    revision=1,
                    active_version=1,
                )
                session.add(row)
                await session.flush()
                await self._configuration(
                    session, row, command.configuration, actor, None, str(command.operation_id)
                )
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="delivery.destination.create",
                        resource_id=row.uid,
                        payload={"version": 1},
                    ),
                )
        except IntegrityError as error:
            raise DomainError(
                "DESTINATION_CONFLICT", "目标名称或创建请求已存在，请核验原记录", 409
            ) from error
        return await self.get(str(command.operation_id), actor)

    async def update(
        self, identifier: str, command: UpdateDestinationCommand, actor: Actor
    ) -> DestinationResponse:
        self.manage(actor)
        try:
            async with self.database.sessions.begin() as session:
                row = await self.row(session, identifier, actor, lock=True)
                if row.revision != command.expected_revision:
                    raise DomainError("REVISION_CONFLICT", "目标已变化，请刷新后重试", 409)
                if row.deleted_at is not None:
                    raise DomainError("DESTINATION_DELETED", "请先恢复已删除目标", 409)
                if row.kind != command.configuration.kind:
                    raise DomainError("DESTINATION_KIND_FIXED", "目标投递方式不可修改", 409)
                previous = await self.version(session, row)
                row.active_version += 1
                row.revision += 1
                row.name, row.description, row.enabled = (
                    command.name,
                    command.description,
                    command.enabled,
                )
                row.updated_at = await database_now(session)
                await self._configuration(
                    session, row, command.configuration, actor, previous, str(command.operation_id)
                )
                record_audit(
                    session,
                    actor,
                    AuditEvent(
                        action="delivery.destination.update",
                        resource_id=row.uid,
                        payload={"version": row.active_version},
                    ),
                )
        except IntegrityError as error:
            raise DomainError(
                "DESTINATION_CONFLICT", "目标名称冲突，本次修改未提交", 409
            ) from error
        return await self.get(identifier, actor)

    async def state(
        self,
        identifier: str,
        expected_revision: int,
        actor: Actor,
        *,
        enabled: bool | None = None,
        delete: bool = False,
        restore: bool = False,
    ) -> DestinationResponse:
        self.manage(actor)
        async with self.database.sessions.begin() as session:
            row = await self.row(session, identifier, actor, lock=True)
            if row.revision != expected_revision:
                raise DomainError("REVISION_CONFLICT", "目标已变化，请刷新后重试", 409)
            now = await database_now(session)
            if delete:
                row.deleted_at, row.enabled, action = now, False, "delete"
            elif restore:
                row.deleted_at, row.enabled, action = None, False, "restore"
            else:
                if row.deleted_at is not None:
                    raise DomainError("DESTINATION_DELETED", "目标已删除", 409)
                row.enabled, action = bool(enabled), "enable" if enabled else "disable"
            row.revision += 1
            row.updated_at = now
            record_audit(
                session,
                actor,
                AuditEvent(
                    action=f"delivery.destination.{action}",
                    resource_id=row.uid,
                    payload={"revision": row.revision},
                ),
            )
        return await self.get(identifier, actor)
