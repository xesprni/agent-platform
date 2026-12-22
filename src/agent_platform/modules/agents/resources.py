"""Agent 配置的授权资源目录；只投影平台登记事实，不探测外部数据源。"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.schemas import (
    DatabaseResourceItem,
    DatabaseResourcePage,
    DatabaseResourceQuery,
    DorisResourceQuery,
)
from agent_platform.modules.connections.doris_models import DorisGrant
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError


class AgentResourceService:
    """配置选择器按绑定协议投影；旧 Doris 授权与新账号执行各自保留语义。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def doris(self, query: DorisResourceQuery, actor: Actor) -> JsonObject:
        """有界联表投影固定修订与实时库表列授权，不加载连接配置或凭据。"""
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        predicates = [
            Connection.tenant_id == actor.tenant_id,
            Connection.kind == "doris",
            ConnectionRevision.tenant_id == actor.tenant_id,
            DorisGrant.tenant_id == actor.tenant_id,
            DorisGrant.enabled.is_(True),
        ]
        if query.connection_id:
            predicates.append(Connection.uid == parse_public_uid(query.connection_id))
        revision = query.revision if query.revision is not None else Connection.active_revision
        # JSON 数据库字段通过 ORM 表达式筛选，避免将地址/配置整列带回应用层。
        base = (
            select(
                Connection.uid.label("connection_id"),
                Connection.name,
                ConnectionRevision.revision,
                Connection.enabled,
                Connection.deleted_at,
                ConnectionRevision.config["doris_version"].as_integer().label("doris_version"),
                DorisGrant.database_name,
                DorisGrant.tables,
            )
            .join(
                ConnectionRevision,
                (ConnectionRevision.connection_id == Connection.id)
                & (ConnectionRevision.revision == revision),
            )
            .join(
                DorisGrant,
                (DorisGrant.connection_id == Connection.id)
                & (DorisGrant.database_name == ConnectionRevision.config["database"].as_string()),
            )
            .where(*predicates)
        )
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        rows = (
            await self.session.execute(
                base.order_by(Connection.name, Connection.id, DorisGrant.database_name)
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        if query.connection_id and not total:
            raise DomainError(
                "AGENT_RESOURCE_NOT_FOUND", "连接、固定修订或有效 Doris 授权不可用", 404
            )
        return {
            "items": [
                {
                    "connection_id": row.connection_id,
                    "name": row.name,
                    "revision": row.revision,
                    "enabled": row.enabled,
                    "deleted": row.deleted_at is not None,
                    "catalog": "internal",
                    "database": row.database_name,
                    "tables": row.tables,
                    **({"doris_version": row.doris_version} if row.doris_version is not None else {}),
                    "can_analyze": Permission.DATA_READ in actor.permissions
                    and Permission.EXECUTE in actor.permissions
                    and row.enabled
                    and row.deleted_at is None,
                }
                for row in rows
            ],
            "total": total or 0,
        }

    async def database(
        self, query: DatabaseResourceQuery, actor: Actor
    ) -> DatabaseResourcePage:
        """有界投影本租户 SQL/Doris 固定修订；新表无需先有 Grant 或登记记录。"""
        actor.require(Permission.READ)
        actor.require(Permission.EDIT)
        predicates = [
            Connection.tenant_id == actor.tenant_id,
            ConnectionRevision.tenant_id == actor.tenant_id,
            Connection.kind.in_(("sql", "doris")),
        ]
        if query.connection_id is not None:
            predicates.append(Connection.uid == parse_public_uid(query.connection_id))
        revision = query.revision if query.revision is not None else Connection.active_revision
        base = (
            select(
                Connection.uid.label("connection_id"),
                Connection.name,
                Connection.kind,
                ConnectionRevision.revision,
                Connection.enabled,
                Connection.deleted_at,
                ConnectionRevision.config["database"].as_string().label("default_database"),
                ConnectionRevision.config["doris_version"].as_integer().label("doris_version"),
            )
            .join(
                ConnectionRevision,
                (ConnectionRevision.connection_id == Connection.id)
                & (ConnectionRevision.revision == revision),
            )
            .where(*predicates)
        )
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        rows = (
            await self.session.execute(
                base.order_by(Connection.name, Connection.id)
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        if query.connection_id is not None and not total:
            raise DomainError("AGENT_RESOURCE_NOT_FOUND", "连接或固定修订不可用", 404)
        return DatabaseResourcePage(
            items=[
                DatabaseResourceItem(
                    connection_id=row.connection_id,
                    name=row.name,
                    kind=row.kind,
                    doris_version=row.doris_version,
                    revision=row.revision,
                    enabled=row.enabled,
                    deleted=row.deleted_at is not None,
                    default_database=row.default_database,
                    can_execute=Permission.EXECUTE in actor.permissions
                    and row.enabled
                    and row.deleted_at is None,
                )
                for row in rows
            ],
            total=total or 0,
        )
