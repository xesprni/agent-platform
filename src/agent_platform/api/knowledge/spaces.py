"""知识库管理路由下的 OpenViking 空间接口。客户端只可提交本地文本。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.knowledge.resources import (
    Browse,
    Document,
    Find,
    Hit,
    Imported,
    Listing,
    Preview,
    ReadLayer,
)
from agent_platform.modules.knowledge.schemas import (
    CreateBase,
    ExpectedRevision,
    Space,
    Spaces,
    UpdateBase,
)
from agent_platform.modules.knowledge.spaces import (
    Health,
    RemoveResource,
    SpaceService,
)

router = APIRouter(prefix="/spaces")


def space_service(request: Request, session: SessionDep) -> SpaceService:
    """复用当前进程的 OpenViking 连接池。"""
    return SpaceService(session, request.app.state.runtime.openviking)


Service = Annotated[SpaceService, Depends(space_service)]


@router.get("/health")
async def health(actor: ActorDep, service: Service) -> Health:
    """检查当前租户认证和服务就绪状态。"""
    return await service.health(actor)


@router.get("")
async def list_spaces(
    actor: ActorDep,
    service: Service,
    offset: Offset = 0,
    limit: Limit = 25,
    include_cleanup: bool = False,
) -> Spaces:
    """当前租户知识空间分页。"""
    return await service.list_spaces(
        actor, offset=offset, limit=limit, include_cleanup=include_cleanup
    )


@router.post("", status_code=201)
async def create_space(actor: ActorDep, service: Service, command: CreateBase) -> Space:
    """新建独立空间根目录。"""
    return await service.create(actor, command)


@router.get("/{base_id}")
async def space(actor: ActorDep, service: Service, base_id: str) -> Space:
    """查看空间元信息。"""
    return await service.detail(actor, base_id)


@router.patch("/{base_id}")
async def edit_space(actor: ActorDep, service: Service, base_id: str, command: UpdateBase) -> Space:
    """更新空间启停及名称。"""
    return await service.update(actor, base_id, command)


@router.delete("/{base_id}")
async def delete_space(
    actor: ActorDep, service: Service, base_id: str, command: ExpectedRevision
) -> Space:
    """整库撤权并删除。"""
    return await service.delete(actor, base_id, command)


@router.post("/{base_id}/cleanup")
async def retry_cleanup(actor: ActorDep, service: Service, base_id: str) -> Space:
    """幂等清理已撤权知识库，未撤权的库不能调用。"""
    return await service.retry_cleanup(actor, base_id)


@router.post("/{base_id}/browse")
async def browse(actor: ActorDep, service: Service, base_id: str, query: Browse) -> Listing:
    """浏览当前目录或子树。"""
    return await service.browse(actor, base_id, query)


@router.post("/{base_id}/documents", status_code=201)
async def upload(actor: ActorDep, service: Service, base_id: str, command: Document) -> Imported:
    """上传 Markdown 或纯文本。"""
    return await service.upload(actor, base_id, command)


@router.delete("/{base_id}/documents")
async def remove_resource(
    actor: ActorDep, service: Service, base_id: str, command: RemoveResource
) -> None:
    """递归删除指定文档或目录。"""
    await service.remove(actor, base_id, command)


@router.post("/{base_id}/content")
async def content(actor: ActorDep, service: Service, base_id: str, query: ReadLayer) -> Preview:
    """读取摘要、概览或全文。"""
    return await service.read(actor, base_id, query)


@router.post("/{base_id}/search")
async def find(actor: ActorDep, service: Service, base_id: str, query: Find) -> list[Hit]:
    """语义或路径查找。"""
    return await service.search(actor, base_id, query)
