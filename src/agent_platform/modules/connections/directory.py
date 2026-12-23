"""连接的非秘密目录；授权条件在分页和计数之前进入同一 ORM 查询。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class ConnectionDirectoryLimits:
    """目录只返回有限公开配置，不能用模型参数扩大范围。"""

    MAX_PAGE: Final = 100
    DEFAULT_PAGE: Final = 30


class ConnectionDirectoryQuery(StrictModel):
    """公开查询；可信 selected_ids 由调用方独立注入。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=ConnectionDirectoryLimits.DEFAULT_PAGE, ge=1, le=ConnectionDirectoryLimits.MAX_PAGE
    )
    include_deleted: bool = False
    category: Literal["database", "http"] | None = None


class ConnectionDetailQuery(StrictModel):
    """revision 缺省读当前，显式修订不存在时不回退 latest。"""

    connection_id: str = Field(min_length=1, max_length=36)
    revision: int | None = Field(default=None, ge=1)


@dataclass(frozen=True, kw_only=True)
class ConnectionDirectoryScope:
    """None 供原租户 HTTP 目录；空元组表示未授予任何连接。"""

    selected_ids: tuple[str, ...] | None = None


class ConnectionDirectoryEntry(StrictModel):
    """当前元数据与所选公开修订分开，绝不包含凭据或密文。"""

    id: str
    name: str
    kind: str
    active_revision: int
    revision: int
    config: JsonObject
    secret_ref: str
    credential_generation: int
    has_credential: bool
    enabled: bool
    deleted_at: datetime | None
    credential_revisions: list[int] | None


class ConnectionDirectoryPage(StrictModel):
    """有界公开目录及同范围总数。"""

    items: list[ConnectionDirectoryEntry]
    total: int


class ConnectionDirectoryReader:
    """只做ORM公开投影，不解析秘密、不借用源端连接。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    _PUBLIC_COLUMNS = (
        Connection.id,
        Connection.uid,
        Connection.tenant_id,
        Connection.name,
        Connection.kind,
        Connection.active_revision,
        Connection.credential_generation,
        Connection.enabled,
        Connection.deleted_at,
        Connection.credential_revisions,
        Connection.created_at,
    )

    async def list(
        self,
        query: ConnectionDirectoryQuery,
        actor: Actor,
        *,
        scope: ConnectionDirectoryScope | None = None,
    ) -> ConnectionDirectoryPage:
        """scope在count/page前过滤，不会先分页全部连接后在内存裁剪。"""
        actor.require(Permission.READ)
        from agent_platform.modules.deliveries.destination_models import DeliveryDestinationVersion

        # 投递目标的各版专属连接只由目标管理页维护，不混入通用资源目录。
        conditions = [
            Connection.tenant_id == actor.tenant_id,
            ~select(DeliveryDestinationVersion.id)
            .where(
                DeliveryDestinationVersion.connection_id == Connection.id,
                DeliveryDestinationVersion.tenant_id == actor.tenant_id,
            )
            .exists(),
        ]
        if query.category == "http":
            conditions.append(Connection.kind == "http")
        elif query.category == "database":
            conditions.append(
                Connection.kind.in_(
                    (
                        "sql",
                        "doris",
                        "postgresql",
                        "sqlserver",
                        "clickhouse",
                        "starrocks",
                        "redis",
                    )
                )
            )
        if not query.include_deleted:
            conditions.append(Connection.deleted_at.is_(None))
        if scope is not None and scope.selected_ids is not None:
            conditions.append(
                Connection.uid.in_([parse_public_uid(value) for value in scope.selected_ids])
            )
        rows = (
            await self.session.execute(
                select(
                    Connection, ConnectionRevision, Connection.credential_ciphertext.is_not(None)
                )
                .options(load_only(*self._PUBLIC_COLUMNS))
                .join(
                    ConnectionRevision,
                    (ConnectionRevision.connection_id == Connection.id)
                    & (ConnectionRevision.tenant_id == Connection.tenant_id)
                    & (ConnectionRevision.revision == Connection.active_revision),
                )
                .where(*conditions)
                .order_by(Connection.created_at.desc(), Connection.id.desc())
                .limit(query.limit)
                .offset(query.offset)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count()).select_from(Connection).where(*conditions)
        )
        return ConnectionDirectoryPage(
            items=[self._entry(row, revision, configured) for row, revision, configured in rows],
            total=total or 0,
        )

    async def get(
        self,
        query: ConnectionDetailQuery,
        actor: Actor,
        *,
        scope: ConnectionDirectoryScope | None = None,
    ) -> ConnectionDirectoryEntry:
        """停用/软删仍可读取公开事实；实际探测/使用另行验证实时可用性。"""
        actor.require(Permission.READ)
        conditions = [
            Connection.uid == parse_public_uid(query.connection_id),
            Connection.tenant_id == actor.tenant_id,
        ]
        if scope is not None and scope.selected_ids is not None:
            conditions.append(
                Connection.uid.in_([parse_public_uid(value) for value in scope.selected_ids])
            )
        found = (
            await self.session.execute(
                select(Connection, Connection.credential_ciphertext.is_not(None))
                .options(load_only(*self._PUBLIC_COLUMNS))
                .where(*conditions)
            )
        ).one_or_none()
        if found is None:
            raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
        row, configured = found
        revision = await self.session.scalar(
            select(ConnectionRevision).where(
                ConnectionRevision.connection_id == row.id,
                ConnectionRevision.tenant_id == actor.tenant_id,
                ConnectionRevision.revision == (query.revision or row.active_revision),
            )
        )
        if revision is None:
            if query.revision is not None:
                raise InputRejectedError(
                    "CONNECTION_REVISION_NOT_FOUND", "指定连接修订不存在，请核对可见连接目录", 404
                )
            raise DomainError("CONNECTION_REVISION_NOT_FOUND", "连接版本不存在", 404)
        return self._entry(row, revision, configured)

    @staticmethod
    def _entry(
        row: Connection, revision: ConnectionRevision, configured: bool
    ) -> ConnectionDirectoryEntry:
        return ConnectionDirectoryEntry(
            id=row.uid,
            name=row.name,
            kind=row.kind,
            active_revision=row.active_revision,
            revision=revision.revision,
            config=JSON_OBJECT_ADAPTER.validate_python(revision.config),
            secret_ref=row.uid,
            credential_generation=row.credential_generation,
            has_credential=configured,
            enabled=row.enabled,
            deleted_at=row.deleted_at,
            credential_revisions=row.credential_revisions,
        )
