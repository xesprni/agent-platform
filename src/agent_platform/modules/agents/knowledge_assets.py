"""OpenViking 授权目录的 ORM 仓储。只写入资产元信息，绝不存储文件或搜索结果。"""

from typing import Final

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.knowledge.resources import Library
from agent_platform.modules.knowledge.schemas import (
    CleanupState,
    CreateBase,
    ExpectedRevision,
    Space,
    Spaces,
    UpdateBase,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

KIND: Final = "openviking"


async def require_spaces(session: AsyncSession, actor: Actor, ids: list[str]) -> None:
    """发布时批量复验授权，拒绝其他租户、旧问答库、重复或已撤销的引用。"""
    if not ids:
        return
    actor.require(Permission.READ)
    available = set(
        await session.scalars(
            select(AgentAsset.uid).where(
                AgentAsset.tenant_id == actor.tenant_id,
                AgentAsset.kind == KIND,
                AgentAsset.uid.in_([parse_public_uid(value) for value in ids]),
                AgentAsset.enabled.is_(True),
                AgentAsset.deleted_at.is_(None),
            )
        )
    )
    if len(available) != len(ids) or available != set(ids):
        raise DomainError("KNOWLEDGE_SCOPE", "知识库绑定无效或已撤销", 403)


class SpaceCatalog:
    """只返回目录值对象，调用者负责事务。修改时锁定资产直至修订、审计一起提交。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _library(actor: Actor, identifier: str) -> Library:
        return Library(tenant_id=actor.tenant_id, actor_id=actor.id, base_id=identifier)

    @classmethod
    def _info(cls, actor: Actor, asset: AgentAsset, cleanup: CleanupState | None = None) -> Space:
        return Space(
            id=asset.uid,
            revision=asset.revision,
            name=asset.name,
            description=asset.description,
            enabled=asset.enabled,
            cleanup_state=cleanup,
            root=cls._library(actor, asset.uid).root,
        )

    @staticmethod
    def _scope(actor: Actor) -> Select[tuple[AgentAsset]]:
        return select(AgentAsset).where(
            AgentAsset.tenant_id == actor.tenant_id,
            AgentAsset.kind == KIND,
            AgentAsset.deleted_at.is_(None),
        )

    async def _asset(self, actor: Actor, identifier: str, *, lock: bool = False) -> AgentAsset:
        actor.require(Permission.CONNECTION_MANAGE if lock else Permission.READ)
        query = (
            self._scope(actor)
            .where(AgentAsset.uid == parse_public_uid(identifier))
            .execution_options(populate_existing=True)
        )
        asset = await self._session.scalar(query.with_for_update() if lock else query)
        if asset is None:
            raise DomainError("KNOWLEDGE_NOT_FOUND", "知识库不存在", 404)
        return asset

    async def active(self, actor: Actor, identifier: str, *, write: bool = False) -> Library:
        """读取实时授权，停用和软删除的空间一律不可用。"""
        asset = await self._asset(actor, identifier, lock=write)
        if not asset.enabled:
            raise DomainError("KNOWLEDGE_DISABLED", "知识库已停用", 403)
        library = self._library(actor, asset.uid)
        return library

    @staticmethod
    def _with_revision() -> Select[tuple[AgentAsset, AgentAssetRevision]]:
        return select(AgentAsset, AgentAssetRevision).join(
            AgentAssetRevision,
            and_(
                AgentAssetRevision.asset_id == AgentAsset.id,
                AgentAssetRevision.revision == AgentAsset.revision,
            ),
        )

    async def list_spaces(
        self, actor: Actor, *, offset: int, limit: int, include_cleanup: bool = False
    ) -> Spaces:
        """普通目录不展示已撤权资源，管理员可按页查看待清理项。"""
        actor.require(Permission.READ)
        if include_cleanup:
            actor.require(Permission.CONNECTION_MANAGE)
            state = AgentAssetRevision.config["cleanup_state"].as_string()
            query = self._with_revision().where(
                AgentAsset.tenant_id == actor.tenant_id,
                AgentAsset.kind == KIND,
                or_(
                    AgentAsset.deleted_at.is_(None),
                    state.in_([CleanupState.PENDING, CleanupState.FAILED]),
                ),
            )
            total = await self._session.scalar(query.with_only_columns(func.count(AgentAsset.id)))
            rows = await self._session.execute(
                query.order_by(AgentAsset.id.desc()).limit(limit).offset(offset)
            )
            return Spaces(
                items=[
                    self._info(
                        actor,
                        asset,
                        CleanupState(rev.config["cleanup_state"]) if asset.deleted_at else None,
                    )
                    for asset, rev in rows
                ],
                total=total or 0,
            )
        active = self._scope(actor)
        total = await self._session.scalar(active.with_only_columns(func.count(AgentAsset.id)))
        assets = await self._session.scalars(
            active.order_by(AgentAsset.id.desc()).limit(limit).offset(offset)
        )
        return Spaces(items=[self._info(actor, row) for row in assets], total=total or 0)

    async def detail(self, actor: Actor, identifier: str) -> Space:
        """管理员也可查看停用空间的元信息。"""
        return self._info(actor, await self._asset(actor, identifier))

    async def _save(
        self, actor: Actor, asset: AgentAsset, action: str, *, cleanup: CleanupState | None = None
    ) -> Space:
        asset.revision += 1
        info = self._info(actor, asset, cleanup)
        config = info.model_dump(mode="json")
        self._session.add(
            AgentAssetRevision(
                asset_id=asset.id, revision=asset.revision, config=config, digest=digest(config)
            )
        )
        record_audit(
            self._session,
            actor,
            AuditEvent(action=action, resource_id=asset.uid, payload={"revision": asset.revision}),
        )
        return info

    async def register(self, actor: Actor, identifier: str, command: CreateBase) -> Space:
        """登记平台生成的全新 ID，不允许认领现有目录。"""
        actor.require(Permission.CONNECTION_MANAGE)
        asset = AgentAsset(
            tenant_id=actor.tenant_id, uid=identifier, kind=KIND, revision=0, **command.model_dump()
        )
        self._session.add(asset)
        await self._session.flush()
        return await self._save(actor, asset, "knowledge.space.create")

    async def _checked(
        self, actor: Actor, identifier: str, command: ExpectedRevision
    ) -> AgentAsset:
        asset = await self._asset(actor, identifier, lock=True)
        if asset.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "知识库已变更，请刷新后重试", 409)
        return asset

    async def update(self, actor: Actor, identifier: str, command: UpdateBase) -> Space:
        """停用会阻止后续调用，已发布的绑定不能绕过。"""
        asset = await self._checked(actor, identifier, command)
        if command.name is not None:
            asset.name = command.name
        if command.description is not None:
            asset.description = command.description
        if command.enabled is not None:
            asset.enabled = command.enabled
        return await self._save(actor, asset, "knowledge.space.update")

    async def revoke(self, actor: Actor, identifier: str, command: ExpectedRevision) -> Space:
        """整库清理前撤权，保留旧修订和审计。"""
        asset = await self._checked(actor, identifier, command)
        asset.enabled = False
        asset.deleted_at = utcnow()
        return await self._save(
            actor, asset, "knowledge.space.revoke", cleanup=CleanupState.PENDING
        )

    async def _revoked(self, actor: Actor, identifier: str) -> tuple[AgentAsset, CleanupState]:
        actor.require(Permission.CONNECTION_MANAGE)
        row = (
            await self._session.execute(
                self._with_revision()
                .where(
                    AgentAsset.tenant_id == actor.tenant_id,
                    AgentAsset.kind == KIND,
                    AgentAsset.uid == parse_public_uid(identifier),
                    AgentAsset.deleted_at.is_not(None),
                    AgentAsset.enabled.is_(False),
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        ).one_or_none()
        if row is None or row[1].config.get("cleanup_state") not in tuple(CleanupState):
            raise DomainError("KNOWLEDGE_NOT_FOUND", "不存在可清理的已撤权知识库", 404)
        return row[0], CleanupState(row[1].config["cleanup_state"])

    async def cleanup_target(self, actor: Actor, identifier: str) -> Space:
        """仅加载已撤权的固定根，重试不能重新启用或认领其他目录。"""
        asset, state = await self._revoked(actor, identifier)
        return self._info(actor, asset, state)

    async def finish_cleanup(self, actor: Actor, identifier: str, *, removed: bool) -> Space:
        """按当前状态锁定提交。并发成功仅审计一次，较晚的失败不得倒退已清理状态。"""
        asset, state = await self._revoked(actor, identifier)
        if state == CleanupState.CLEANED:
            return self._info(actor, asset, state)
        if removed:
            return await self._save(
                actor, asset, "knowledge.space.removed", cleanup=CleanupState.CLEANED
            )
        return await self._save(
            actor, asset, "knowledge.space.cleanup_failed", cleanup=CleanupState.FAILED
        )
