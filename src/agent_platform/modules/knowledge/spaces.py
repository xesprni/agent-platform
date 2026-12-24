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
    CleanupState,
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

    async def list_spaces(
        self, actor: Actor, *, offset: int, limit: int, include_cleanup: bool = False
    ) -> Spaces:
        """按页查看授权目录，不请求上游。"""
        return await self._catalog.list_spaces(
            actor, offset=offset, limit=limit, include_cleanup=include_cleanup
        )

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
        info = await self._catalog.revoke(actor, identifier, command)
        await self._session.commit()
        return await self._cleanup(actor, info)

    async def retry_cleanup(self, actor: Actor, identifier: str) -> Space:
        """管理员显式重试，已确认清理时直接返回，不再发出远程请求。"""
        info = await self._catalog.cleanup_target(actor, identifier)
        await self._session.commit()
        if info.cleanup_state == CleanupState.CLEANED:
            return info
        return await self._cleanup(actor, info)

    async def _cleanup(self, actor: Actor, info: Space) -> Space:
        # 若进程取消或保存失败，已提交的 pending/failed 修订仍可重试。
        try:
            await self._store.remove(self._library(actor, info.id), "", whole=True)
            removed = True
        except DomainError as error:
            removed = error.code == "OPENVIKING_MISSING"
        final = await self._catalog.finish_cleanup(actor, info.id, removed=removed)
        await self._session.commit()
        if final.cleanup_state != CleanupState.CLEANED:
            raise DomainError(
                "KNOWLEDGE_CLEANUP", "知识库已撤权，远端待清理，请在服务恢复后重试清理", 502
            )
        return final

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
        try:
            result = await self._store.upload(library, command)
        except DomainError as error:
            if error.code == "OPENVIKING_TIMEOUT":
                await self._audit_upload(actor, library, "unknown")
            raise
        await self._audit_upload(actor, library, result.state)
        return result

    async def _audit_upload(self, actor: Actor, library: Library, state: str) -> None:
        """独立提交观察到的结果，超时不代表上传已撤回。"""
        record_audit(
            self._session,
            actor,
            AuditEvent(
                action="knowledge.upload",
                resource_id=library.base_id,
                payload={"state": state},
            ),
        )
        await self._session.commit()

    async def remove(self, actor: Actor, identifier: str, command: RemoveResource) -> None:
        """目录递归删除后重建语义索引可能仍在队列中。"""
        library = await self._active(actor, identifier, write=True)
        await self._store.remove(library, command.path)
        record_audit(
            self._session, actor, AuditEvent(action="knowledge.remove", resource_id=library.base_id)
        )
        await self._session.commit()
