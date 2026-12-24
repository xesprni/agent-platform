"""HTTP 身份和资源依赖；请求体永远不能注入 actor/tenant。"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import RevocationHandler
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder

bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    """读取进程内已验证配置。"""
    return request.app.state.settings


def get_database(request: Request) -> Database:
    """共享池而非共享 Session。"""
    return request.app.state.database


async def get_session(
    database: Annotated[Database, Depends(get_database)],
    request: Request,
) -> AsyncIterator[AsyncSession]:
    """每个请求独立 Session，异常退出自动回滚未提交事务。"""
    async with database.sessions() as session:
        request.state.business_session = session
        try:
            yield session
        finally:
            request.state.business_session = None


async def get_actor(
    token: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    request: Request,
) -> Actor:
    """Bearer 经过认证后产生可信身份，实时权限不来自客户端声明。"""
    if token is None:
        raise DomainError("UNAUTHENTICATED", "请先登录", 401)
    actor = await IdentityService(session, settings).authenticate(token.credentials)
    request.state.authenticated_actor = actor
    if request.url.path.startswith("/admin/platform/") and actor.kind != "human":
        raise DomainError("HUMAN_REQUIRED", "管理接口只接受人工身份", 403)
    return actor


async def get_enrollment_actor(
    token: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Actor:
    """仅本人绑定/摘要入口使用；返回零业务权限的未完成2FA主体。"""
    if token is None:
        raise DomainError("UNAUTHENTICATED", "请先登录", 401)
    actor = await IdentityService(session, settings).authenticate(
        token.credentials, allow_enrollment=True
    )
    if actor.kind != "human":
        raise DomainError("HUMAN_REQUIRED", "仅人工账号可完成个人认证", 403)
    return actor


EnrollmentActorDep = Annotated[Actor, Depends(get_enrollment_actor)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
ActorDep = Annotated[Actor, Depends(get_actor)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
DatabaseDep = Annotated[Database, Depends(get_database)]


def get_metrics(request: Request) -> MetricsRecorder:
    """读取宿主显式构建的进程指标，数据库会话不携带遥测依赖。"""
    return request.app.state.runtime.metrics


MetricsDep = Annotated[MetricsRecorder, Depends(get_metrics)]


def login_revocation_handler(request: Request) -> RevocationHandler | None:
    """只有装配了本地 CLI 运行时的 API 进程才有待回收登录。"""
    runtime = getattr(request.app.state, "runtime", None)
    cli = getattr(runtime, "cli", None)
    return cli.logins.revoke if cli is not None else None
