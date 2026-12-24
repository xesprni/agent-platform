"""知识空间管理入口。保留历史 Workflow 问答修订路由，与新空间按资源类型隔离。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.api.knowledge.spaces import router as space_router
from agent_platform.modules.knowledge.schemas import (
    CreateArticle,
    CreateBase,
    ExpectedRevision,
    Search,
    UpdateArticle,
    UpdateBase,
)
from agent_platform.modules.knowledge.service import KnowledgeService
from agent_platform.shared.schemas import JsonObject

router = APIRouter(prefix="/admin/platform/knowledge-bases", tags=["知识库"])
router.include_router(space_router)
Keyword = Annotated[str, Query(max_length=500)]
Revision = Annotated[int | None, Query(ge=1)]


@router.get("")
async def bases(
    session: SessionDep, actor: ActorDep, q: Keyword = "", offset: Offset = 0, limit: Limit = 30
) -> JsonObject:
    """按名称查看本租户知识库。"""
    return await KnowledgeService(session).list_bases(actor, q=q, offset=offset, limit=limit)


@router.post("", status_code=201)
async def create(command: CreateBase, session: SessionDep, actor: ActorDep) -> JsonObject:
    """新建知识库并写入初始修订。"""
    return await KnowledgeService(session).create(actor, command)


@router.get("/{base_id}")
async def detail(base_id: str, session: SessionDep, actor: ActorDep) -> JsonObject:
    """读取当前目录详情。"""
    return await KnowledgeService(session).detail(actor, base_id)


@router.patch("/{base_id}")
async def update(
    base_id: str, command: UpdateBase, session: SessionDep, actor: ActorDep
) -> JsonObject:
    """原子保存名称、说明和可用状态。"""
    return await KnowledgeService(session).update(actor, base_id, command)


@router.delete("/{base_id}")
async def remove(
    base_id: str, command: ExpectedRevision, session: SessionDep, actor: ActorDep
) -> JsonObject:
    """软删除知识库并撤销新检索。"""
    return await KnowledgeService(session).delete(actor, base_id, command)


@router.get("/{base_id}/versions")
async def versions(
    base_id: str, session: SessionDep, actor: ActorDep, offset: Offset = 0, limit: Limit = 30
) -> JsonObject:
    """列出供流程固定引用的修订元数据。"""
    return await KnowledgeService(session).versions(actor, base_id, offset=offset, limit=limit)


@router.get("/{base_id}/articles")
async def articles(
    base_id: str,
    session: SessionDep,
    actor: ActorDep,
    q: Keyword = "",
    revision: Revision = None,
    offset: Offset = 0,
    limit: Limit = 30,
) -> JsonObject:
    """可查看当前条目或指定修订中的条目。"""
    return await KnowledgeService(session).articles(
        actor, base_id, q=q, offset=offset, limit=limit, revision=revision
    )


@router.post("/{base_id}/articles", status_code=201)
async def create_article(
    base_id: str, command: CreateArticle, session: SessionDep, actor: ActorDep
) -> JsonObject:
    """创建有来源的问答条目。"""
    return await KnowledgeService(session).create_article(actor, base_id, command)


@router.get("/{base_id}/articles/{article_id}")
async def article(
    base_id: str, article_id: str, session: SessionDep, actor: ActorDep, revision: Revision = None
) -> JsonObject:
    """通过条目 ID 和知识库修订查阅引用的原文。"""
    return await KnowledgeService(session).article(actor, base_id, article_id, revision=revision)


@router.patch("/{base_id}/articles/{article_id}")
async def update_article(
    base_id: str, article_id: str, command: UpdateArticle, session: SessionDep, actor: ActorDep
) -> JsonObject:
    """按条目修订防止覆盖并发编辑。"""
    return await KnowledgeService(session).edit_article(actor, base_id, article_id, command)


@router.delete("/{base_id}/articles/{article_id}")
async def remove_article(
    base_id: str, article_id: str, command: ExpectedRevision, session: SessionDep, actor: ActorDep
) -> JsonObject:
    """从当前知识库撤下条目，历史修订保留。"""
    return await KnowledgeService(session).edit_article(actor, base_id, article_id, command)


@router.post("/{base_id}/search")
async def search(base_id: str, command: Search, session: SessionDep, actor: ActorDep) -> JsonObject:
    """使用与流程节点相同的检索逻辑试查。"""
    return await KnowledgeService(session).search(actor, base_id, command)
