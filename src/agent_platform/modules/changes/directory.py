"""策略版本与候选目录的ORM读取投影；HTTP与Agent共享范围和分页条件。"""

from __future__ import annotations

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.component_schemas import CandidateComponentLimits
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class PolicyDirectoryQuery(StrictModel):
    """目录分页统一有界，过滤发生在count/page之前。"""

    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=CandidateComponentLimits.DEFAULT_PAGE_SIZE,
        ge=1,
        le=CandidateComponentLimits.MAX_PAGE_SIZE,
    )


class PolicyVersionDirectoryQuery(PolicyDirectoryQuery):
    """指定策略的不可变版本目录。"""

    policy_id: str = Field(min_length=1, max_length=36)


class ChangeDirectoryQuery(PolicyDirectoryQuery):
    """可按策略/候选进一步收权；可信授权ID由独立方法参数提供。"""

    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    change_id: str | None = Field(default=None, min_length=1, max_length=36)
    status: ChangeStatus | None = None


class DirectoryPage[T](StrictModel):
    """类型化目录页，不向跨模块调用方返回ORM实体。"""

    items: list[T]
    total: int


class PolicyVersionDirectoryItem(OrmResponse):
    """版本摘要不包含bundle，后续正文使用精确版本读取。"""

    id: str
    policy_id: str
    version: int
    content_digest: str
    created_at: UtcDatetime


class PolicyVersionRecord(PolicyVersionDirectoryItem):
    """原HTTP目录保留完整正文契约，Agent摘要读取不会投影此列。"""

    bundle: JsonObject


class ChangeDirectoryItem(OrmResponse):
    """候选摘要不包含正文或报告，读取单项另用固定候选入口。"""

    id: str
    policy_id: str
    revision: int
    origin: str
    status: str
    base_version: int | None
    content_digest: str
    created_at: UtcDatetime


class ChangeDirectoryRecord(ChangeDirectoryItem):
    """HTTP现有候选目录字段，不对历史正文填默认值。"""

    bundle: JsonObject
    check_report: JsonObject | None


class PolicyDirectoryReader:
    """只读目录；selected_policy_ids=None只能由可信入口授予租户维护范围。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _version_conditions(
        self, query: PolicyVersionDirectoryQuery, actor: Actor
    ) -> list[ColumnElement[bool]]:
        actor.require(Permission.READ)
        policy_id = await self.session.scalar(
            select(Policy.id).where(
                Policy.uid == parse_public_uid(query.policy_id), Policy.tenant_id == actor.tenant_id
            )
        )
        if policy_id is None:
            raise DomainError("NOT_FOUND", "策略不存在", 404)
        return [
            PolicyVersion.tenant_id == actor.tenant_id,
            PolicyVersion.policy_id == policy_id,
        ]

    @staticmethod
    def _draft_conditions(
        query: ChangeDirectoryQuery, actor: Actor, selected_policy_ids: frozenset[str] | None
    ) -> list[ColumnElement[bool]]:
        actor.require(Permission.READ)
        conditions = [
            Change.tenant_id == actor.tenant_id,
            Change.status != ChangeStatus.ARCHIVED,
            Change.bundle["schema_version"].as_integer() == 2,
            select(Policy.id)
            .where(
                Policy.id == Change.policy_id,
                Policy.tenant_id == actor.tenant_id,
                Policy.deleted_at.is_(None),
            )
            .correlate(Change)
            .exists(),
        ]
        if selected_policy_ids is not None:
            conditions.append(
                Change.policy_id.in_(
                    select(Policy.id).where(
                        Policy.uid.in_([parse_public_uid(value) for value in selected_policy_ids])
                    )
                )
            )
        if query.policy_id is not None:
            conditions.append(
                Change.policy_id.in_(
                    select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id))
                )
            )
        if query.status is not None:
            conditions.append(Change.status == query.status)
        if query.change_id is not None:
            conditions.append(Change.uid == parse_public_uid(query.change_id))
        return conditions

    async def versions(
        self, query: PolicyVersionDirectoryQuery, actor: Actor
    ) -> DirectoryPage[PolicyVersionDirectoryItem]:
        """只投影摘要列，有界读取包括软删策略已存在的历史版本。"""
        conditions = await self._version_conditions(query, actor)
        rows = await self.session.execute(
            select(
                Policy.uid.label("parent_uid"),
                Policy.uid.label("policy_id"),
                PolicyVersion.version,
                PolicyVersion.content_digest,
                PolicyVersion.created_at,
            )
            .join(Policy, Policy.id == PolicyVersion.policy_id)
            .where(*conditions)
            .order_by(PolicyVersion.version.desc())
            .offset(query.offset)
            .limit(query.limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PolicyVersion).where(*conditions)
        )
        return DirectoryPage(
            items=[
                PolicyVersionDirectoryItem.model_validate(
                    {**row._mapping, "id": f"{row.parent_uid}:{row.version}"}
                )
                for row in rows
            ],
            total=total or 0,
        )

    async def version_records(
        self, query: PolicyVersionDirectoryQuery, actor: Actor
    ) -> DirectoryPage[PolicyVersionRecord]:
        """HTTP兼容的完整正文页，范围条件与摘要页共用。"""
        conditions = await self._version_conditions(query, actor)
        rows = await self.session.execute(
            select(PolicyVersion, Policy.uid)
            .join(Policy, Policy.id == PolicyVersion.policy_id)
            .where(*conditions)
            .order_by(PolicyVersion.version.desc())
            .offset(query.offset)
            .limit(query.limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(PolicyVersion).where(*conditions)
        )
        return DirectoryPage(
            items=[
                PolicyVersionRecord(
                    id=f"{uid}:{row.version}",
                    policy_id=uid,
                    version=row.version,
                    content_digest=row.content_digest,
                    created_at=row.created_at,
                    bundle=row.bundle,
                )
                for row, uid in rows
            ],
            total=total or 0,
        )

    async def drafts(
        self,
        query: ChangeDirectoryQuery,
        actor: Actor,
        *,
        selected_policy_ids: frozenset[str] | None = None,
    ) -> DirectoryPage[ChangeDirectoryItem]:
        """摘要列查询；空授权集合返回空页，绝不解释为全部。"""
        conditions = self._draft_conditions(query, actor, selected_policy_ids)
        rows = await self.session.execute(
            select(
                Change.uid.label("id"),
                Policy.uid.label("policy_id"),
                Change.revision,
                Change.origin,
                Change.status,
                Change.base_version,
                Change.content_digest,
                Change.created_at,
            )
            .join(Policy, Policy.id == Change.policy_id)
            .where(*conditions)
            .order_by(Change.created_at.desc(), Change.id.desc())
            .offset(query.offset)
            .limit(query.limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(Change).where(*conditions)
        )
        return DirectoryPage(
            items=[ChangeDirectoryItem.model_validate(row._mapping) for row in rows],
            total=total or 0,
        )

    async def draft_records(
        self, query: ChangeDirectoryQuery, actor: Actor
    ) -> DirectoryPage[ChangeDirectoryRecord]:
        """原HTTP完整候选页，与工具摘要共用过滤语义及稳定排序。"""
        conditions = self._draft_conditions(query, actor, None)
        rows = await self.session.execute(
            select(Change, Policy.uid)
            .join(Policy, Policy.id == Change.policy_id)
            .where(*conditions)
            .order_by(Change.created_at.desc(), Change.id.desc())
            .offset(query.offset)
            .limit(query.limit)
        )
        total = await self.session.scalar(
            select(func.count()).select_from(Change).where(*conditions)
        )
        return DirectoryPage(
            items=[
                ChangeDirectoryRecord(
                    id=row.uid,
                    policy_id=uid,
                    revision=row.revision,
                    origin=row.origin,
                    status=row.status,
                    base_version=row.base_version,
                    content_digest=row.content_digest,
                    created_at=row.created_at,
                    bundle=row.bundle,
                    check_report=row.check_report,
                )
                for row, uid in rows
            ],
            total=total or 0,
        )
