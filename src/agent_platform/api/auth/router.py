"""人工认证HTTP：输入、Cookie和CSRF适配，安全状态由应用服务统一处理。"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from agent_platform.api.auth.schemas import (
    Completed,
    CsrfView,
    EnrollmentView,
    MeView,
    Reauthenticated,
    SessionPage,
)
from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    EnrollmentActorDep,
    SessionDep,
    SettingsDep,
    bearer,
    get_enrollment_actor,
    login_revocation_handler,
)
from agent_platform.bootstrap.console_setup import (
    ConfigureAdministrator,
    ConsoleSetup,
    ConsoleSetupStatus,
)
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_guard import AccessGuard
from agent_platform.modules.identity.csrf import BrowserSecurity
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.schemas import (
    Actor,
    CreateIdentityCommand,
    LoginCommand,
    Permission,
)
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import (
    ChallengePurpose,
    ChangePasswordCommand,
    ConfirmEnrollmentCommand,
    DisableFactorCommand,
    EnrollmentCommand,
    LoginComplete,
    LoginMetadata,
    MfaRequired,
    ReauthenticateCommand,
    RecoverMfaCommand,
    SessionGrant,
    SetPasswordCommand,
    VerifyMfaCommand,
)
from agent_platform.modules.identity.session_models import AuthSession, MfaFactor
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.theme import SaveUserTheme, UserThemeService, UserThemeView
from agent_platform.shared.contracts import DomainError

router = APIRouter(prefix="/admin/platform/auth", tags=["身份"])


def auth_service(request: Request, session: SessionDep, settings: SettingsDep) -> SessionService:
    """登出、重放、过量会话淘汰和凭据代数变化共用提交后撤销通知。"""
    return SessionService(session, settings, on_revoke=login_revocation_handler(request))


def metadata(request: Request) -> LoginMetadata:
    """来源仅用ASGI直连信息，不信任客户端自行提交的转发头。"""
    return LoginMetadata(
        ip=request.client.host[:64] if request.client else None,
        user_agent=request.headers.get("user-agent", "")[:256],
    )


def deliver(
    grant: SessionGrant,
    request: Request,
    response: Response,
    security: BrowserSecurity,
    browser: bool = True,
) -> LoginComplete:
    """事务提交后才交付令牌；严格CLI兼容模式不设置自动认证Cookie。"""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    if browser:
        remaining = int(
            (
                grant.response.session_expires_at.replace(tzinfo=UTC) - datetime.now(UTC)
            ).total_seconds()
        )
        security.set_refresh(response, grant.refresh_token, remaining)
        grant.response.csrf_token = security.bootstrap(request, response, grant.refresh_token)
    return grant.response


@router.get("/csrf", response_model=CsrfView)
async def csrf(request: Request, response: Response, settings: SettingsDep) -> CsrfView:
    """登录前建立绑定引导，刷新后按新Cookie重新获取。"""
    security = BrowserSecurity(settings)
    response.headers["Cache-Control"] = "no-store"
    # 只报告浏览器是否带了续期 Cookie。存在并不代表有效，仍须走完整校验。
    return CsrfView(
        csrf_token=security.bootstrap(request, response),
        has_refresh_cookie=security.refresh_cookie in request.cookies,
    )


@router.get("/setup")
async def setup_status(
    response: Response, database: DatabaseDep, settings: SettingsDep
) -> ConsoleSetupStatus:
    """首次打开管理台时读取部署租户的当前安装状态。"""
    response.headers["Cache-Control"] = "no-store"
    return await ConsoleSetup(database, settings).status()


@router.post("/setup", status_code=201)
async def setup_console(
    command: ConfigureAdministrator,
    request: Request,
    response: Response,
    database: DatabaseDep,
    settings: SettingsDep,
) -> Completed:
    """验证来源与 CSRF，在首次设置窗口内准备 Agent 状态表并创建管理员。"""
    BrowserSecurity(settings).verify(request)
    await ConsoleSetup(database, settings).configure(command)
    response.headers["Cache-Control"] = "no-store"
    return Completed()


@router.post("/login", response_model=LoginComplete | MfaRequired)
async def login(
    command: LoginCommand,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> LoginComplete | MfaRequired:
    """所有人工账号默认须完成 MFA 才能访问业务。只有显式本机开发模式允许密码登录。"""
    security = BrowserSecurity(settings)
    browser = security.verify(request, allow_cli=True)
    if "tenant_id" not in command.model_fields_set:
        command = command.model_copy(update={"tenant_id": settings.bootstrap_tenant_id})
    if command.tenant_id != settings.bootstrap_tenant_id:
        raise DomainError("INVALID_CREDENTIALS", "认证信息无效或已失效", 401)
    result = await auth_service(request, session, settings).login(command, metadata(request))
    response.headers["Cache-Control"] = "no-store"
    return (
        deliver(result, request, response, security, browser)
        if isinstance(result, SessionGrant)
        else result
    )


@router.post("/mfa/verify", response_model=LoginComplete)
async def verify_mfa(
    command: VerifyMfaCommand,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> LoginComplete:
    """MFA挑战不可直接作为Bearer；OTP/恢复码在事务内单次消费。"""
    security = BrowserSecurity(settings)
    browser = security.verify(request, allow_cli=True)
    result = await auth_service(request, session, settings).verify_mfa(command, metadata(request))
    return deliver(result, request, response, security, browser)


@router.post("/refresh", response_model=LoginComplete)
async def refresh(
    request: Request, response: Response, session: SessionDep, settings: SettingsDep
) -> LoginComplete:
    """只通过安全Cookie续期，不接受正文或URL的refresh。"""
    security = BrowserSecurity(settings)
    security.verify(request)
    token = request.cookies.get(security.refresh_cookie)
    if token is None:
        raise DomainError("UNAUTHENTICATED", "请重新登录", 401)
    grant = await auth_service(request, session, settings).refresh(token, metadata(request))
    return deliver(grant, request, response, security)


@router.get("/me", response_model=MeView)
async def me(actor: EnrollmentActorDep, session: SessionDep, response: Response) -> MeView:
    """保持原扁平身份响应，同时返回当前因子与会话截止摘要。"""
    factor = await session.scalar(
        select(MfaFactor.id).where(
            MfaFactor.identity_id == actor.internal_id, MfaFactor.enabled.is_(True)
        )
    )
    current = await session.scalar(
        select(AuthSession).where(
            AuthSession.uid == parse_public_uid(actor.session_id or ""),
            AuthSession.identity_id == actor.internal_id,
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return MeView(
        **actor.model_dump(),
        internal_id=actor.internal_id,
        mfa_enabled=factor is not None,
        mfa_required=current is None or current.requires_login_mfa,
        session_expires_at=current.effective_expires_at if current is not None else None,
    )


@router.get("/me/theme")
async def read_theme(actor: ActorDep, session: SessionDep, response: Response) -> UserThemeView:
    """读取登录账号的完整主题，未设置时返回系统默认快照。"""
    response.headers["Cache-Control"] = "no-store"
    return await UserThemeService(session).read(actor)


@router.put("/me/theme")
async def save_theme(
    command: SaveUserTheme, actor: ActorDep, session: SessionDep, response: Response
) -> UserThemeView:
    """按本人主题修订保存，成功后所有设备重新读取时生效。"""
    response.headers["Cache-Control"] = "no-store"
    return await UserThemeService(session).save(command, actor)


@router.post("/logout", status_code=204, openapi_extra={"security": [{}]})
async def logout(
    request: Request,
    response: Response,
    token: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: SessionDep,
    settings: SettingsDep,
) -> None:
    """浏览器以当前refresh Cookie及来源/CSRF撤销该会话；无Cookie时要求有效Bearer。"""
    security = BrowserSecurity(settings)
    security.verify(request, allow_cli=True)
    service = auth_service(request, session, settings)
    refresh = request.cookies.get(security.refresh_cookie)
    if refresh is not None:
        await service.logout_with_refresh(refresh)
    else:
        actor = await get_enrollment_actor(token, session, settings)
        await service.logout(actor)
    security.clear(response)


@router.post("/logout-all", status_code=204)
async def logout_all(
    request: Request,
    response: Response,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> None:
    """退出全部设备，同时提升凭据epoch。"""
    security = BrowserSecurity(settings)
    security.verify(request, allow_cli=True)
    await auth_service(request, session, settings).logout(actor, all_sessions=True)
    security.clear(response)


@router.post("/session/activity", response_model=Completed)
async def activity(
    request: Request, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> Completed:
    """按最小间隔记录本人活动，绝不提高认证等级或延长会话。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    await auth_service(request, session, settings).activity(actor)
    return Completed()


@router.get("/sessions", response_model=SessionPage)
async def sessions(
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    offset: Offset = 0,
    limit: Limit = 30,
) -> dict[str, object]:
    """分页读取本人设备会话。"""
    return await SessionService(session, settings).sessions(actor, offset, limit)


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: str,
    request: Request,
    response: Response,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> None:
    """只能撤销本人会话，无法通过公开UUID越权。"""
    security = BrowserSecurity(settings)
    security.verify(request, allow_cli=True)
    await auth_service(request, session, settings).logout(actor, session_uid=session_id)
    if actor.session_id == session_id:
        security.clear(response)


@router.post("/reauthenticate", response_model=Reauthenticated)
async def reauthenticate(
    command: ReauthenticateCommand,
    request: Request,
    response: Response,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> Reauthenticated:
    """按当前会话的认证方式验证本人，成功后记录实际认证时间。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    service = auth_service(request, session, settings)
    identity, row = await service.reauthenticate(actor, command)
    service.event(identity, "auth.reauthenticated", row.uid)
    await service.commit()
    response.headers["Cache-Control"] = "no-store"
    return Reauthenticated(authenticated_at=row.auth_time, auth_methods=row.auth_methods)


@router.put("/password", response_model=Completed)
async def password(
    command: ChangePasswordCommand,
    request: Request,
    response: Response,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> Completed:
    """管理员使用当前密码和已绑定因子改密，成功后所有设备重新登录。"""
    security = BrowserSecurity(settings)
    security.verify(request, allow_cli=True)
    await auth_service(request, session, settings).change_password(actor, command)
    security.clear(response)
    return Completed()


@router.post("/activate", response_model=Completed)
async def activate(
    command: SetPasswordCommand,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> Completed:
    """一次激活只设置密码，不获取业务登录会话。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    await auth_service(request, session, settings).set_password(command, ChallengePurpose.ACTIVATION)
    response.headers["Cache-Control"] = "no-store"
    return Completed()


@router.post("/reset-password", response_model=Completed)
async def reset_password(
    command: SetPasswordCommand,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> Completed:
    """消费受限恢复凭据，不更改MFA启用事实。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    await auth_service(request, session, settings).set_password(command, ChallengePurpose.PASSWORD_RESET)
    response.headers["Cache-Control"] = "no-store"
    return Completed()


@router.post("/mfa/recover", response_model=Completed)
async def recover_mfa(
    command: RecoverMfaCommand,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> Completed:
    """本人以当前密码和专用凭据恢复MFA；完成后正常重登，不签发会话。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    await auth_service(request, session, settings).recover_mfa(command, metadata(request))
    response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache"})
    return Completed()


@router.post("/mfa/enroll", response_model=EnrollmentView)
async def enroll(
    command: EnrollmentCommand,
    request: Request,
    response: Response,
    actor: EnrollmentActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> dict[str, str | datetime]:
    """创建短期待确认绑定，秘密只显示一次。"""
    BrowserSecurity(settings).verify(request, allow_cli=True)
    result = await auth_service(request, session, settings).enroll(actor, command.password)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/mfa/confirm", response_model=LoginComplete)
async def confirm(
    command: ConfirmEnrollmentCommand,
    request: Request,
    response: Response,
    actor: EnrollmentActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> LoginComplete:
    """本人确认后启用MFA；替换全新会话并一次返回恢复码。"""
    security = BrowserSecurity(settings)
    browser = security.verify(request, allow_cli=True)
    result = await auth_service(request, session, settings).confirm(actor, command, metadata(request))
    return deliver(result, request, response, security, browser)


@router.post("/mfa/disable", response_model=LoginComplete)
async def disable(
    command: DisableFactorCommand,
    request: Request,
    response: Response,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> LoginComplete:
    """验证本人当前密码及已绑定动态码或恢复码，成功后撤销旧会话并关闭验证器。"""
    security = BrowserSecurity(settings)
    browser = security.verify(request, allow_cli=True)
    result = await auth_service(request, session, settings).disable(actor, command, metadata(request))
    return deliver(result, request, response, security, browser)


@router.post("/identities", response_model=Actor, status_code=201)
async def create_identity(
    command: CreateIdentityCommand, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> Actor:
    """旧身份管理入口保留既有显式权限边界。"""
    await AccessGuard(session, local_dev_skip_mfa=settings.local_dev_skip_mfa).lock(
        actor, Permission.IDENTITY_MANAGE
    )
    return await IdentityService(session, settings).create(command, actor)


@router.post("/identities/{identity_id}/api-keys")
async def issue_key(
    identity_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> dict[str, str]:
    """兼容内部服务key明文仅一次返回。"""
    await AccessGuard(session, local_dev_skip_mfa=settings.local_dev_skip_mfa).lock(
        actor, Permission.IDENTITY_MANAGE
    )
    return await IdentityService(session, settings).issue_key(identity_id, actor)


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_key(
    key_id: str, actor: ActorDep, session: SessionDep, settings: SettingsDep
) -> None:
    """撤销内部服务key，应用专用主体不能通过此入口生成管理Bearer。"""
    await AccessGuard(session, local_dev_skip_mfa=settings.local_dev_skip_mfa).lock(
        actor, Permission.IDENTITY_MANAGE
    )
    row = await session.scalar(
        select(ApiKey)
        .join(Identity, Identity.id == ApiKey.identity_id)
        .where(ApiKey.uid == parse_public_uid(key_id), Identity.tenant_id == actor.tenant_id)
    )
    if row is None:
        raise DomainError("NOT_FOUND", "密钥不存在", 404)
    row.enabled = False
    record_audit(
        session, actor, AuditEvent(action="security.credentials.revoked", resource_id=row.uid)
    )
    await session.commit()
