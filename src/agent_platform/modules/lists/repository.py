"""名单 ORM 查询端口；所有资源读取均限定可信租户与有界分页。"""

import builtins
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.lists.contracts import ListEntryQuery, ListErrorCode, ListQuery
from agent_platform.modules.lists.models import RiskList, RiskListEntry, RiskListRevision
from agent_platform.shared.contracts import DomainError


class ListRepository:
    """会话由用例拥有；不自行提交，锁定读取必须刷新 identity map。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self, list_id: str, tenant_id: str, *, lock: bool = False, include_deleted: bool = False
    ) -> RiskList:
        """读取本租户名单；锁定修改时取得数据库最新修订。"""
        statement = select(RiskList).where(
            RiskList.uid == parse_public_uid(list_id), RiskList.tenant_id == tenant_id
        )
        if not include_deleted:
            statement = statement.where(RiskList.deleted_at.is_(None))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(statement)
        if row is None:
            raise DomainError(ListErrorCode.NOT_FOUND, "名单不存在", 404)
        return row

    async def revision(self, list_id: int, revision: int, tenant_id: str) -> RiskListRevision:
        """读取固定修订，不回退当前版本。"""
        row = await self.session.scalar(
            select(RiskListRevision).where(
                RiskListRevision.list_id == list_id,
                RiskListRevision.revision == revision,
                RiskListRevision.tenant_id == tenant_id,
            )
        )
        if row is None:
            raise DomainError(ListErrorCode.REVISION_NOT_FOUND, "名单定义修订不存在", 404)
        return row

    async def list(
        self, query: ListQuery, tenant_id: str, selected_ids: tuple[str, ...] | None
    ) -> tuple[builtins.list[RiskList], int]:
        """授权过滤在 LIMIT 之前执行，空 selected_ids 不会扩大范围。"""
        conditions: builtins.list[ColumnElement[bool]] = [
            RiskList.tenant_id == tenant_id,
            RiskList.deleted_at.is_(None),
        ]
        if selected_ids is not None:
            conditions.append(
                RiskList.uid.in_(
                    [uid for value in selected_ids if (uid := parse_public_uid(value))]
                )
            )
        if query.kind is not None:
            conditions.append(RiskList.kind == query.kind.value)
        if query.enabled is not None:
            conditions.append(RiskList.enabled == query.enabled)
        if query.search:
            conditions.append(
                or_(
                    RiskList.name.contains(query.search, autoescape=True),
                    RiskList.code.contains(query.search, autoescape=True),
                )
            )
        rows = list(
            (
                await self.session.scalars(
                    select(RiskList)
                    .where(*conditions)
                    .order_by(RiskList.created_at.desc(), RiskList.id.desc())
                    .offset(query.offset)
                    .limit(query.limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(RiskList).where(*conditions)
        )
        return rows, total or 0

    async def entry(self, list_id: int, entry_id: str, tenant_id: str) -> RiskListEntry:
        """读取本名单有效行，成员停用不等于删除。"""
        row = await self.session.scalar(
            select(RiskListEntry).where(
                RiskListEntry.uid == parse_public_uid(entry_id),
                RiskListEntry.list_id == list_id,
                RiskListEntry.tenant_id == tenant_id,
                RiskListEntry.deleted_at.is_(None),
            )
        )
        if row is None:
            raise DomainError(ListErrorCode.ENTRY_NOT_FOUND, "名单成员不存在", 404)
        return row

    async def entry_by_digest(
        self, list_id: int, match_digest: str, tenant_id: str
    ) -> RiskListEntry | None:
        """唯一索引精确读取，不按 JSON 字段扫描全部成员。"""
        return await self.session.scalar(
            select(RiskListEntry).where(
                RiskListEntry.tenant_id == tenant_id,
                RiskListEntry.list_id == list_id,
                RiskListEntry.active_match_digest == match_digest,
            )
        )

    async def has_entries(self, list_id: int, tenant_id: str) -> bool:
        """仅判断存在性，字段变更不得触发无界成员迁移。"""
        return (
            await self.session.scalar(
                select(RiskListEntry.id)
                .where(
                    RiskListEntry.list_id == list_id,
                    RiskListEntry.tenant_id == tenant_id,
                    RiskListEntry.deleted_at.is_(None),
                )
                .limit(1)
            )
        ) is not None

    async def entries(
        self, list_id: int, query: ListEntryQuery, tenant_id: str, now: datetime
    ) -> tuple[builtins.list[RiskListEntry], int]:
        """对同一过滤稳定排序，数量与正文分开读取。"""
        conditions: builtins.list[ColumnElement[bool]] = [
            RiskListEntry.tenant_id == tenant_id,
            RiskListEntry.list_id == list_id,
            RiskListEntry.deleted_at.is_(None),
        ]
        if query.enabled is not None:
            conditions.append(RiskListEntry.enabled == query.enabled)
        if query.expired is True:
            conditions.append(RiskListEntry.expires_at <= now)
        elif query.expired is False:
            conditions.append(
                or_(RiskListEntry.expires_at.is_(None), RiskListEntry.expires_at > now)
            )
        rows = list(
            (
                await self.session.scalars(
                    select(RiskListEntry)
                    .where(*conditions)
                    .order_by(RiskListEntry.created_at.desc(), RiskListEntry.id.desc())
                    .offset(query.offset)
                    .limit(query.limit)
                )
            ).all()
        )
        total = await self.session.scalar(
            select(func.count()).select_from(RiskListEntry).where(*conditions)
        )
        return rows, total or 0
