"""兼容旧 Workflow 的固定 FAQ 答复及引用。新知识空间使用 spaces.SpaceService。"""

from typing import Final

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware, new_id, utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.knowledge.retrieval import retrieve
from agent_platform.modules.knowledge.schemas import (
    Article,
    CreateArticle,
    CreateBase,
    ExpectedRevision,
    KnowledgeSnapshot,
    Search,
    UpdateArticle,
    UpdateBase,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, digest

KIND: Final = "knowledge"
MAX_SNAPSHOT_BYTES: Final = 1024 * 1024


class KnowledgeService:
    """所有目录和固定版本读取先约束租户；修改持有资产行锁直至审计和版本提交。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _base(
        self, tenant_id: str, base_id: str, *, lock: bool = False, include_deleted: bool = False
    ) -> AgentAsset:
        query = (
            select(AgentAsset)
            .where(
                AgentAsset.tenant_id == tenant_id,
                AgentAsset.kind == KIND,
                AgentAsset.uid == parse_public_uid(base_id),
            )
            .execution_options(populate_existing=True)
        )
        if not include_deleted:
            query = query.where(AgentAsset.deleted_at.is_(None))
        if lock:
            query = query.with_for_update()
        asset = await self.session.scalar(query)
        if asset is None:
            raise DomainError("KNOWLEDGE_NOT_FOUND", "知识库不存在", 404)
        return asset

    async def _snapshot(self, asset: AgentAsset, revision: int | None = None) -> KnowledgeSnapshot:
        config = await self.session.scalar(
            select(AgentAssetRevision.config).where(
                AgentAssetRevision.asset_id == asset.id,
                AgentAssetRevision.revision == (asset.revision if revision is None else revision),
            )
        )
        if config is None:
            raise DomainError("KNOWLEDGE_REVISION_NOT_FOUND", "此知识库修订不存在", 404)
        return KnowledgeSnapshot.model_validate(config)

    @staticmethod
    def _check_revision(actual: int, command: ExpectedRevision) -> None:
        if actual != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "内容已被修改，请刷新后重试", 409)

    @staticmethod
    def _info(asset: AgentAsset, count: int) -> JsonObject:
        return {
            "id": asset.uid,
            "name": asset.name,
            "description": asset.description,
            "enabled": asset.enabled,
            "revision": asset.revision,
            "article_count": count,
            "created_at": aware(asset.created_at).isoformat(),
        }

    async def list_bases(self, actor: Actor, *, q: str, offset: int, limit: int) -> JsonObject:
        """目录分页只投影条目数，不拉取问答正文。"""
        actor.require(Permission.READ)
        filters = [
            AgentAsset.tenant_id == actor.tenant_id,
            AgentAsset.kind == KIND,
            AgentAsset.deleted_at.is_(None),
        ]
        if q.strip():
            filters.append(AgentAsset.name.contains(q.strip(), autoescape=True))
        total = await self.session.scalar(
            select(func.count()).select_from(AgentAsset).where(*filters)
        )
        rows = await self.session.execute(
            select(AgentAsset, func.json_length(AgentAssetRevision.config, "$.articles"))
            .join(
                AgentAssetRevision,
                and_(
                    AgentAssetRevision.asset_id == AgentAsset.id,
                    AgentAssetRevision.revision == AgentAsset.revision,
                ),
            )
            .where(*filters)
            .order_by(AgentAsset.created_at.desc(), AgentAsset.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return {"items": [self._info(asset, count) for asset, count in rows], "total": total or 0}

    async def detail(self, actor: Actor, base_id: str) -> JsonObject:
        actor.require(Permission.READ)
        asset = await self._base(actor.tenant_id, base_id)
        return self._info(asset, len((await self._snapshot(asset)).articles))

    async def versions(self, actor: Actor, base_id: str, *, offset: int, limit: int) -> JsonObject:
        actor.require(Permission.READ)
        asset = await self._base(actor.tenant_id, base_id)
        rows = await self.session.execute(
            select(
                AgentAssetRevision.revision,
                AgentAssetRevision.digest,
                AgentAssetRevision.created_at,
            )
            .where(AgentAssetRevision.asset_id == asset.id)
            .order_by(AgentAssetRevision.revision.desc())
            .offset(offset)
            .limit(limit)
        )
        return {
            "total": asset.revision,
            "items": [
                {"revision": rev, "digest": hash_, "created_at": aware(created).isoformat()}
                for rev, hash_, created in rows
            ],
        }

    async def _save(
        self,
        actor: Actor,
        asset: AgentAsset,
        snapshot: KnowledgeSnapshot,
        action: str,
        *,
        article_id: str | None = None,
    ) -> None:
        config = snapshot.model_dump(mode="json")
        if len(canonical_json(config).encode()) > MAX_SNAPSHOT_BYTES:
            raise DomainError("KNOWLEDGE_SIZE_EXCEEDED", "此知识库正文已超过 1 MiB", 422)
        asset.revision += 1
        asset.name, asset.description, asset.enabled = (
            snapshot.name,
            snapshot.description,
            snapshot.enabled,
        )
        self.session.add(
            AgentAssetRevision(
                asset_id=asset.id, revision=asset.revision, config=config, digest=digest(config)
            )
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=f"knowledge.{action}",
                resource_id=asset.uid,
                payload={"revision": asset.revision, "article_id": article_id},
            ),
        )
        await self.session.commit()

    async def create(self, actor: Actor, command: CreateBase) -> JsonObject:
        actor.require(Permission.CONNECTION_MANAGE)
        asset = AgentAsset(tenant_id=actor.tenant_id, kind=KIND, revision=0, **command.model_dump())
        self.session.add(asset)
        await self.session.flush()
        await self._save(actor, asset, KnowledgeSnapshot(**command.model_dump()), "create")
        return self._info(asset, 0)

    async def update(self, actor: Actor, base_id: str, command: UpdateBase) -> JsonObject:
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self._base(actor.tenant_id, base_id, lock=True)
        self._check_revision(asset.revision, command)
        current = await self._snapshot(asset)
        changes = command.model_dump(exclude={"expected_revision"}, exclude_none=True)
        snapshot = current.model_copy(update=changes)
        await self._save(actor, asset, snapshot, "update")
        return self._info(asset, len(snapshot.articles))

    async def delete(self, actor: Actor, base_id: str, command: ExpectedRevision) -> JsonObject:
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self._base(actor.tenant_id, base_id, lock=True)
        self._check_revision(asset.revision, command)
        asset.deleted_at = utcnow()
        snapshot = await self._snapshot(asset)
        snapshot.enabled = False
        await self._save(actor, asset, snapshot, "delete")
        return self._info(asset, len(snapshot.articles))

    async def articles(
        self,
        actor: Actor,
        base_id: str,
        *,
        q: str,
        offset: int,
        limit: int,
        revision: int | None = None,
    ) -> JsonObject:
        actor.require(Permission.READ)
        asset = await self._base(actor.tenant_id, base_id)
        rows = (await self._snapshot(asset, revision)).articles
        term = q.strip().casefold()
        if term:
            rows = [
                item
                for item in rows
                if any(
                    term in phrase.casefold()
                    for phrase in (item.question, item.source, *item.aliases)
                )
            ]
        return {
            "items": [row.model_dump() for row in rows[offset : offset + limit]],
            "total": len(rows),
        }

    @staticmethod
    def _article(snapshot: KnowledgeSnapshot, article_id: str) -> Article:
        for article in snapshot.articles:
            if article.id == article_id:
                return article
        raise DomainError("KNOWLEDGE_ARTICLE_NOT_FOUND", "问答条目不存在", 404)

    async def article(
        self, actor: Actor, base_id: str, article_id: str, *, revision: int | None
    ) -> JsonObject:
        actor.require(Permission.READ)
        asset = await self._base(actor.tenant_id, base_id, include_deleted=revision is not None)
        return self._article(await self._snapshot(asset, revision), article_id).model_dump()

    async def create_article(
        self, actor: Actor, base_id: str, command: CreateArticle
    ) -> JsonObject:
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self._base(actor.tenant_id, base_id, lock=True)
        snapshot = await self._snapshot(asset)
        article = Article(id=new_id(), revision=1, **command.model_dump())
        snapshot.articles.append(article)
        await self._save(actor, asset, snapshot, "article.create", article_id=article.id)
        return article.model_dump()

    async def edit_article(
        self, actor: Actor, base_id: str, article_id: str, command: UpdateArticle | ExpectedRevision
    ) -> JsonObject:
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self._base(actor.tenant_id, base_id, lock=True)
        snapshot = await self._snapshot(asset)
        old = self._article(snapshot, article_id)
        self._check_revision(old.revision, command)
        if isinstance(command, UpdateArticle):
            changes = command.model_dump(exclude_none=True, exclude={"expected_revision"})
            article = old.model_copy(update={**changes, "revision": old.revision + 1})
            snapshot.articles[snapshot.articles.index(old)] = article
            action = "article.update"
        else:
            article = old
            snapshot.articles.remove(old)
            action = "article.delete"
        await self._save(actor, asset, snapshot, action, article_id=article.id)
        return article.model_dump()

    async def _active(self, tenant_id: str, base_id: str) -> AgentAsset:
        asset = await self._base(tenant_id, base_id)
        if not asset.enabled:
            raise DomainError("KNOWLEDGE_DISABLED", "知识库已停用", 409)
        return asset

    async def _active_snapshot(self, asset: AgentAsset, revision: int) -> KnowledgeSnapshot:
        snapshot = await self._snapshot(asset, revision)
        if not snapshot.enabled:
            raise DomainError("KNOWLEDGE_DISABLED", "所选知识库修订已停用", 409)
        return snapshot

    async def require_revision(self, *, tenant_id: str, base_id: str, revision: int) -> None:
        """发布与运行时复用同一个租户、资源状态和固定修订检查。"""
        asset = await self._active(tenant_id, base_id)
        await self._active_snapshot(asset, revision)

    async def lookup(
        self, *, tenant_id: str, base_id: str, revision: int | None, query: str
    ) -> JsonObject:
        """由已鉴权的入口或运行上下文提供租户；执行前检查当前启用状态，按固定正文检索。"""
        asset = await self._active(tenant_id, base_id)
        selected = asset.revision if revision is None else revision
        snapshot = await self._active_snapshot(asset, selected)
        current = snapshot if selected == asset.revision else await self._snapshot(asset)
        return retrieve(
            snapshot,
            base_id=asset.uid,
            revision=selected,
            query=query,
            active_articles={article.id for article in current.articles if article.enabled},
        )

    async def search(self, actor: Actor, base_id: str, command: Search) -> JsonObject:
        actor.require(Permission.READ)
        return await self.lookup(
            tenant_id=actor.tenant_id,
            base_id=base_id,
            revision=command.revision,
            query=command.query,
        )
