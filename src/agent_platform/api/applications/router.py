"""人工应用管理协议；业务授权和事务统一交给应用服务。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.modules.applications.reader import ApplicationReader
from agent_platform.modules.applications.schemas import (
    ApplicationPage,
    ApplicationView,
    CreateApplication,
    CredentialIssued,
    CredentialPage,
    IssueCredential,
    UpdateApplication,
)
from agent_platform.modules.applications.service import ApplicationService

router = APIRouter(prefix="/admin/riskcenter/applications", tags=["应用"])


def application_service(session: SessionDep, settings: SettingsDep) -> ApplicationService:
    """为应用及凭据管理装配当前部署的会话验证策略。"""
    return ApplicationService(session, local_dev_skip_mfa=settings.local_dev_skip_mfa)


ApplicationServiceDep = Annotated[ApplicationService, Depends(application_service)]


@router.get("", response_model=ApplicationPage)
async def applications(
    session: SessionDep,
    actor: ActorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> ApplicationPage:
    """有界应用目录。"""
    return await ApplicationReader(session).page(actor, limit=limit, offset=offset)


@router.get("/{application_id}", response_model=ApplicationView)
async def application(
    application_id: UUID, session: SessionDep, actor: ActorDep
) -> ApplicationView:
    """读取同租户应用安全摘要。"""
    return await ApplicationReader(session).get(str(application_id), actor)


@router.post("", response_model=ApplicationView, status_code=201)
async def create_application(
    command: CreateApplication, service: ApplicationServiceDep, actor: ActorDep
) -> ApplicationView:
    """原子建立独占service主体及简化应用。"""
    return await service.create(command, actor)


@router.patch("/{application_id}", response_model=ApplicationView)
async def update_application(
    application_id: UUID, command: UpdateApplication, service: ApplicationServiceDep, actor: ActorDep
) -> ApplicationView:
    """资料或启停使用CAS；启停需要原因。"""
    return await service.update(str(application_id), command, actor)


@router.get("/{application_id}/credentials", response_model=CredentialPage)
async def credential_history(
    application_id: UUID,
    session: SessionDep,
    actor: ActorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> CredentialPage:
    """同租户完整凭据历史，分页响应永不包含秘密。"""
    return await ApplicationReader(session).credentials(
        str(application_id), actor, limit=limit, offset=offset
    )


@router.post("/{application_id}/credentials", response_model=CredentialIssued, status_code=201)
async def credentials(
    application_id: UUID,
    command: IssueCredential,
    service: ApplicationServiceDep,
    actor: ActorDep,
    response: Response,
) -> CredentialIssued:
    """一次秘密响应禁止缓存。"""
    response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache"})
    return await service.issue(str(application_id), command, actor)


@router.delete("/{application_id}/credentials/{credential_id}", status_code=204)
async def revoke(
    application_id: UUID, credential_id: UUID, service: ApplicationServiceDep, actor: ActorDep
) -> None:
    """禁用凭据立即拒绝新开放请求，不取消已接受运行。"""
    await service.revoke(str(application_id), str(credential_id), actor)
