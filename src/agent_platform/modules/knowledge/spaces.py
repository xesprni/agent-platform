"""OpenViking 空间用例。平台只管理授权目录和审计，索引和文档从不写入资产修订。"""

from typing import Literal

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.knowledge_assets import SpaceCatalog
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.knowledge.resources import (
    Browse,
    Document,
    Find,
    Hit,
    Imported,
    KnowledgeLimits,
    Library,
    Listing,
    Preview,
    ReadLayer,
    ResourceStore,
)
from agent_platform.modules.knowledge.schemas import (
    CreateBase,
    ExpectedRevision,
    Space,
    Spaces,
    UpdateBase,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import StrictModel


class Health(StrictModel):
    """脱敏的当前租户可用状态。"""

    status: Literal["ready", "unconfigured", "unavailable"]
    message: str


class RemoveResource(StrictModel):
    """只能删除指定资源，整库删除需额外的修订检查。"""

    path: str = Field(min_length=1, max_length=KnowledgeLimits.PATH_CHARS)


class SpaceService:
    """管理端与工具共享空间边界。独占短会话，外部请求前释放所有数据库锁。"""

    def __init__(self, session: AsyncSession, store: ResourceStore) -> None:
        self._session = session
        self._store = store
        self._catalog = SpaceCatalog(session)

    @staticmethod
    def _library(actor: Actor, identifier: str) -> Library:
        return Library(tenant_id=actor.tenant_id, actor_id=actor.id, base_id=identifier)

    async def _active(self, actor: Actor, identifier: str, *, write: bool = False) -> Library:
        library = await self._catalog.active(actor, identifier, write=write)
        await self._session.commit()
        return library

    async def health(self, actor: Actor) -> Health:
        """只返回安全提示，不向浏览器提供服务地址或凭据。"""
        actor.require(Permission.READ)
        if not self._store.configured(actor.tenant_id):
            return Health(
                status="unconfigured",
                message="请联系管理员配置 OpenViking 服务地址、认证模式和租户凭据。",
            )
        await self._session.commit()
        try:
            await self._store.health(actor.tenant_id, actor.id)
        except DomainError as error:
            return Health(status="unavailable", message=error.message)
        return Health(status="ready", message="知识服务已连接")

    async def list_spaces(self, actor: Actor, *, offset: int, limit: int) -> Spaces:
        """按页查看授权目录，不请求上游。"""
        return await self._catalog.list_spaces(actor, offset=offset, limit=limit)

    async def detail(self, actor: Actor, identifier: str) -> Space:
        """查阅指定空间的授权状态。"""
        return await self._catalog.detail(actor, identifier)

    async def create(self, actor: Actor, command: CreateBase) -> Space:
        """上游成功后才登记。数据库失败遗留的空根无授权，不能通过请求重新认领。"""
        actor.require(Permission.CONNECTION_MANAGE)
        identifier = new_id()
        await self._session.commit()
        await self._store.create(self._library(actor, identifier))
        space = await self._catalog.register(actor, identifier, command)
        await self._session.commit()
        return space

    async def update(self, actor: Actor, identifier: str, command: UpdateBase) -> Space:
        """以调用方看到的修订更新元信息。"""
        space = await self._catalog.update(actor, identifier, command)
        await self._session.commit()
        return space

    async def delete(self, actor: Actor, identifier: str, command: ExpectedRevision) -> Space:
        """先原子撤权，后移除上游根。清理失败仍保留撤权和审计，不自动重发。"""
        actor.require(Permission.CONNECTION_MANAGE)
        await self._session.commit()
        await self._store.health(actor.tenant_id, actor.id)
        info = await self._catalog.revoke(actor, identifier, command)
        await self._session.commit()
        try:
            await self._store.remove(self._library(actor, info.id), "", whole=True)
        except DomainError:
            raise DomainError(
                "KNOWLEDGE_CLEANUP", "知识库已撤权，远端清理未确认，请管理员按撤权审计核验", 502
            ) from None
        record_audit(
            self._session, actor, AuditEvent(action="knowledge.space.removed", resource_id=info.id)
        )
        await self._session.commit()
        return info

    async def browse(self, actor: Actor, identifier: str, query: Browse) -> Listing:
        """按目录逐页读取索引。"""
        return await self._store.browse(await self._active(actor, identifier), query)

    async def read(self, actor: Actor, identifier: str, query: ReadLayer) -> Preview:
        """只读取显式选择的层级。"""
        return await self._store.read(await self._active(actor, identifier), query)

    async def search(
        self, actor: Actor, identifier: str, query: Find, *, summaries: bool = False
    ) -> list[Hit]:
        """检索范围不可通过 query 扩大。"""
        return await self._store.search(
            await self._active(actor, identifier), query, summaries=summaries
        )

    async def upload(self, actor: Actor, identifier: str, command: Document) -> Imported:
        """正文仅发往上游，审计只记库和处理状态。"""
        library = await self._active(actor, identifier, write=True)
        result = await self._store.upload(library, command)
        record_audit(
            self._session,
            actor,
            AuditEvent(
                action="knowledge.upload",
                resource_id=library.base_id,
                payload={"state": result.state},
            ),
        )
        await self._session.commit()
        return result

    async def remove(self, actor: Actor, identifier: str, command: RemoveResource) -> None:
        """目录递归删除后重建语义索引可能仍在队列中。"""
        library = await self._active(actor, identifier, write=True)
        await self._store.remove(library, command.path)
        record_audit(
            self._session, actor, AuditEvent(action="knowledge.remove", resource_id=library.base_id)
        )
        await self._session.commit()
