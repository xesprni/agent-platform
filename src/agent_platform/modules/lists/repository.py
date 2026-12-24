"""名单 ORM 查询端口；所有资源读取均限定可信租户与有界分页。"""

import builtins
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.lists.contracts import ListEntryQuery, ListErrorCode, ListQuery
from agent_platform.modules.lists.models import ManagedList, ManagedListEntry, ManagedListRevision
from agent_platform.shared.contracts import DomainError


class ListRepository:
    """会话由用例拥有；不自行提交，锁定读取必须刷新 identity map。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, list_id: str, tenant_id: str, *, lock: bool = False, include_deleted: bool = False
    ) -> ManagedList:
        """读取本租户名单；锁定修改时取得数据库最新修订。"""
        statement = select(ManagedList).where(
            ManagedList.uid == parse_public_uid(list_id), ManagedList.tenant_id == tenant_id
        )
        if not include_deleted:
            statement = statement.where(ManagedList.deleted_at.is_(None))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(statement)
        if row is None:
            raise DomainError(ListErrorCode.NOT_FOUND, "名单不存在", 404)
        return row

    async def revision(self, list_id: int, revision: int, tenant_id: str) -> ManagedListRevision:
        """读取固定修订，不回退当前版本。"""
        row = await self.session.scalar(
            select(ManagedListRevision).where(
                ManagedListRevision.list_id == list_id,
                ManagedListRevision.revision == revision,
                ManagedListRevision.tenant_id == tenant_id,
            )
        )
        if row is None:
            raise DomainError(ListErrorCode.REVISION_NOT_FOUND, "名单定义修订不存在", 404)
        return row

    async def list(
        self, query: ListQuery, tenant_id: str, selected_ids: tuple[str, ...] | None
    ) -> tuple[builtins.list[ManagedList], int]:
        """授权过滤在 LIMIT 之前执行，空 selected_ids 不会扩大范围。"""
        conditions: builtins.list[ColumnElement[bool]] = [
            ManagedList.tenant_id == tenant_id,
            ManagedList.deleted_at.is_(None),
        ]
        if selected_ids is not None:
            conditions.append(
                ManagedList.uid.in_(
                    [uid for value in selected_ids if (uid := parse_public_uid(value))]
                )
            )
        if query.kind is not None:
            conditions.append(ManagedList.kind == query.kind.value)
        if query.enabled is not None:
            conditions.append(ManagedList.enabled == query.enabled)
        if query.search:
            conditions.append(
                or_(
                    ManagedList.name.contains(query.search, autoescape=True),
                    ManagedList.code.contains(query.search, autoescape=True),
                )
            )
        rows = list(
            (
                await self.session.scalars(
                    select(ManagedList)
                    .where(*conditions)
                    .order_by(ManagedList.created_at.desc(), ManagedList.id.desc())
                    .offset(query.offset)
                    .limit(query.limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(ManagedList).where(*conditions)
        )
        return rows, total or 0

    async def entry(self, list_id: int, entry_id: str, tenant_id: str) -> ManagedListEntry:
        """读取本名单有效行，成员停用不等于删除。"""
        row = await self.session.scalar(
            select(ManagedListEntry).where(
                ManagedListEntry.uid == parse_public_uid(entry_id),
                ManagedListEntry.list_id == list_id,
                ManagedListEntry.tenant_id == tenant_id,
                ManagedListEntry.deleted_at.is_(None),
            )
        )
        if row is None:
            raise DomainError(ListErrorCode.ENTRY_NOT_FOUND, "名单成员不存在", 404)
        return row

    async def entry_by_digest(
        self, list_id: int, match_digest: str, tenant_id: str
    ) -> ManagedListEntry | None:
        """唯一索引精确读取，不按 JSON 字段扫描全部成员。"""
        return await self.session.scalar(
            select(ManagedListEntry).where(
                ManagedListEntry.tenant_id == tenant_id,
                ManagedListEntry.list_id == list_id,
                ManagedListEntry.active_match_digest == match_digest,
            )
        )

    async def has_entries(self, list_id: int, tenant_id: str) -> bool:
        """仅判断存在性，字段变更不得触发无界成员迁移。"""
        return (
            await self.session.scalar(
                select(ManagedListEntry.id)
                .where(
                    ManagedListEntry.list_id == list_id,
                    ManagedListEntry.tenant_id == tenant_id,
                    ManagedListEntry.deleted_at.is_(None),
                )
                .limit(1)
            )
        ) is not None

    async def entries(
        self, list_id: int, query: ListEntryQuery, tenant_id: str, now: datetime
    ) -> tuple[builtins.list[ManagedListEntry], int]:
        """对同一过滤稳定排序，数量与正文分开读取。"""
        conditions: builtins.list[ColumnElement[bool]] = [
            ManagedListEntry.tenant_id == tenant_id,
            ManagedListEntry.list_id == list_id,
            ManagedListEntry.deleted_at.is_(None),
        ]
        if query.enabled is not None:
            conditions.append(ManagedListEntry.enabled == query.enabled)
        if query.expired is True:
            conditions.append(ManagedListEntry.expires_at <= now)
        elif query.expired is False:
            conditions.append(
                or_(ManagedListEntry.expires_at.is_(None), ManagedListEntry.expires_at > now)
            )
        rows = list(
            (
                await self.session.scalars(
                    select(ManagedListEntry)
                    .where(*conditions)
                    .order_by(ManagedListEntry.created_at.desc(), ManagedListEntry.id.desc())
                    .offset(query.offset)
                    .limit(query.limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(ManagedListEntry).where(*conditions)
        )
        return rows, total or 0
