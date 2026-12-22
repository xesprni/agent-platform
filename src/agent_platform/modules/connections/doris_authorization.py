"""实时授权校验：账号、Profile、源端授权和连接版本必须同时有效。"""

import re

from sqlalchemy import select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.connections.doris_models import DorisGrant
from agent_platform.modules.connections.doris_schemas import (
    DatabaseAccountAccess,
    DatabaseToolContext,
    DorisAccess,
    DorisBindingMismatch,
    DorisGrantCommand,
    DorisToolContext,
)
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError, InputRejectedError


class DorisAuthorizer:
    """每次调用重新读取授权；外部 I/O 前释放数据库事务。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def authorize(
        self, connection_id: str, database_name: str, context: DorisToolContext
    ) -> DorisAccess:
        """拒绝未绑定连接及撤权，错误不包含越权对象名称。"""
        execution = context.execution
        bindings = [
            binding
            for binding in context.bindings
            if binding.connection_id == connection_id and binding.database == database_name
        ]
        async with self.database.sessions() as session:
            identity = await session.scalar(
                select(Identity).where(
                    Identity.uid == parse_public_uid(execution.actor_id),
                    Identity.tenant_id == execution.tenant_id,
                )
            )
            if (
                identity is None
                or not identity.enabled
                or identity.tenant_id != execution.tenant_id
                or Permission.DATA_READ not in execution.permissions
            ):
                raise DomainError("DORIS_ACCESS_DENIED", "Doris 资源未授权", 403)
            # Application runs carry a fixed RunAccessContext. Re-check it
            # before reading the connection so disabling the application or
            # revoking its policy cannot bypass this tool gateway. Ordinary
            # human/service runs use their normal identity checks only.
            if getattr(identity, "service_purpose", None) == "application":
                await ApplicationExecutionGuard(self.database).check(execution)
            current = await AuthorizationReader(session).actor(identity)
            actor = current.model_copy(update={"permissions": current.permissions & execution.permissions})
            if Permission.DATA_READ not in actor.permissions:
                raise DomainError("DORIS_ACCESS_DENIED", "Doris 资源未授权", 403)
            # 先复验实时身份，缺绑定不能掩盖撤权；只有明确未执行的输入选错可解释后继续。
            if not bindings:
                raise DorisBindingMismatch()
            if len(bindings) != 1:
                raise DomainError("DORIS_ACCESS_DENIED", "Doris 资源未授权", 403)
            binding = bindings[0]
            grant = await session.scalar(
                select(DorisGrant).where(
                    DorisGrant.tenant_id == execution.tenant_id,
                    DorisGrant.connection_id.in_(
                        select(Connection.id).where(
                            Connection.uid == parse_public_uid(connection_id),
                            Connection.tenant_id == execution.tenant_id,
                        )
                    ),
                    DorisGrant.database_name == database_name,
                    DorisGrant.enabled.is_(True),
                )
            )
            if not grant or not set(binding.tables).issubset(grant.tables):
                raise DomainError("DORIS_ACCESS_DENIED", "Doris 资源未授权", 403)
            connection = await ConnectionService(session, self.settings).snapshot(
                connection_id, binding.revision, actor
            )
            if connection.kind != "doris" or connection.config.database != database_name:
                raise DomainError("DORIS_ACCESS_DENIED", "仅允许固定 Doris 连接的内部数据库", 403)
            return DorisAccess(
                connection=connection,
                binding=binding,
                columns={name: grant.tables[name] for name in binding.tables},
            )

    async def grant(
        self, connection_id: str, command: DorisGrantCommand, actor: Actor
    ) -> dict[str, object]:
        """管理员对专属库/受控视图的源端隔离承担配置责任；所有列显式授权。"""
        actor.require(Permission.CONNECTION_MANAGE)
        identifiers = [
            command.database,
            *command.tables,
            *(column for columns in command.tables.values() for column in columns),
        ]
        if any(
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", item) for item in identifiers
        ) or any(
            not columns or len(columns) != len(set(columns)) for columns in command.tables.values()
        ):
            raise DomainError(
                "DORIS_INVALID_ARGUMENT", "库表列必须为显式有效标识符，不允许空列或通配符"
            )
        async with self.database.sessions.begin() as session:
            connection = await ConnectionService(session, self.settings).get(
                connection_id, actor, lock=True
            )
            if connection.kind != "doris":
                raise DomainError("DORIS_INVALID_ARGUMENT", "只允许为 Doris 连接设置授权")
            row = await session.scalar(
                select(DorisGrant).where(
                    DorisGrant.tenant_id == actor.tenant_id,
                    DorisGrant.connection_id == connection.id,
                    DorisGrant.database_name == command.database,
                )
            )
            if row is None:
                row = DorisGrant(
                    tenant_id=actor.tenant_id,
                    connection_id=connection.id,
                    database_name=command.database,
                )
                session.add(row)
            row.tables, row.source_isolation, row.enabled = (
                command.tables,
                command.source_isolation,
                command.enabled,
            )
        return command.model_dump()


class DatabaseAccountAuthorizer:
    """账号执行只验证平台身份、租户和固定连接；不读取旧 DorisGrant。

    READ/EXECUTE 是平台工具入口权限，不表示数据库账号只读。源端 DQL、DML、
    DDL、函数和跨库能力由绑定连接的真实数据库账号负责。
    """

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def authorize(
        self, connection_id: str, context: DatabaseToolContext
    ) -> DatabaseAccountAccess:
        """每次执行及回执复用均重验实时身份；外部 I/O 前释放 ORM 会话。"""
        bindings = [item for item in context.bindings if item.connection_id == connection_id]
        execution = context.execution
        async with self.database.sessions() as session:
            identity = await session.scalar(
                select(Identity).where(
                    Identity.uid == parse_public_uid(execution.actor_id),
                    Identity.tenant_id == execution.tenant_id,
                )
            )
            # 外部应用的服务身份只有 EXECUTE 与 DATA_READ。其 database.execute
            # 绑定由固定 Workflow 节点提供，不应为满足连接执行再授予管理台 READ。
            required = (
                frozenset({Permission.EXECUTE, Permission.DATA_READ})
                if identity is not None and getattr(identity, "service_purpose", None) == "application"
                else frozenset({Permission.READ, Permission.EXECUTE})
            )
            if (
                identity is None
                or not identity.enabled
                or identity.tenant_id != execution.tenant_id
                or not required.issubset(execution.permissions)
            ):
                raise DomainError("DATABASE_ACCESS_DENIED", "数据库连接未授权", 403)
            # Do this before selecting the account or connection snapshot. The
            # fixed application authorization is the outer boundary and must
            # be live for every execution and receipt re-validation.
            if getattr(identity, "service_purpose", None) == "application":
                await ApplicationExecutionGuard(self.database).check(execution)
            current = await AuthorizationReader(session).actor(identity)
            actor = current.model_copy(update={"permissions": current.permissions & execution.permissions})
            if not required.issubset(actor.permissions):
                raise DomainError("DATABASE_ACCESS_DENIED", "数据库连接未授权", 403)
            if not bindings:
                raise InputRejectedError(
                    "DATABASE_ACCESS_DENIED", "工具传入的连接ID不在本次运行的绑定中，本次未发送SQL", 403,
                    correction="从本轮工具描述或 connections.list/get 的账号执行绑定标记核对连接ID；"
                    "只选择明确已绑定连接，不扩大授权、不重发历史SQL。无可用绑定时向用户说明。",
                )
            if len(bindings) != 1:
                raise DomainError("DATABASE_ACCESS_DENIED", "数据库连接固定绑定不唯一", 403)
            binding = bindings[0]
            connection = await ConnectionService(session, self.settings).snapshot(
                connection_id, binding.revision, actor
            )
            if connection.kind not in {"sql", "doris"}:
                raise DomainError("DATABASE_ACCESS_DENIED", "连接不支持数据库执行", 403)
            return DatabaseAccountAccess(connection=connection, binding=binding)
