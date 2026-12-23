"""身份应用服务：Argon2、限期 JWT、可撤销服务 key。"""

import asyncio
import hashlib
import secrets
from datetime import UTC, datetime

import jwt
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_bootstrap import AccessBootstrapService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import AuthorizationMode, IdentityKind
from agent_platform.modules.identity.initial_admin import InitialAdministrator
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.passwords import password_hash
from agent_platform.modules.identity.schemas import (
    Actor,
    CreateIdentityCommand,
    HumanPermissions,
    LoginCommand,
    Permission,
)
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    SessionAccess,
    SessionGrant,
)
from agent_platform.modules.identity.session_models import AuthSession, MfaFactor
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.modules.identity.tokens import ConsoleClaims, ConsoleTokens
from agent_platform.shared.contracts import DomainError


class IdentityService:
    """入口共用此服务，权限从数据库实时读取，停用立即作用于后续调用。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.passwords = password_hash()

    @staticmethod
    def actor(identity: Identity) -> Actor:
        """人工按当前类型投影，legacy服务剥除人工能力；角色服务用AuthorizationReader。"""
        is_admin = identity.kind == IdentityKind.HUMAN and identity.is_admin is True
        return Actor(
            id=identity.uid,
            internal_id=identity.id,
            tenant_id=identity.tenant_id,
            username=identity.username,
            kind=identity.kind,
            permissions=HumanPermissions.current(is_admin=is_admin)
            if identity.kind == IdentityKind.HUMAN
            else frozenset(identity.permissions) - AuthorizationReader.SERVICE_FORBIDDEN,
            is_admin=is_admin,
        )

    async def bootstrap(self) -> None:
        """部署命令幂等初始化管理员；API 启动不自动迁移或创建账号。"""
        if self.settings.bootstrap_password is None:
            raise DomainError(
                "BOOTSTRAP_PASSWORD_REQUIRED", "初始化需要 AGENT_PLATFORM_BOOTSTRAP_PASSWORD"
            )
        existing = await self.session.scalar(
            select(Identity).where(
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
                Identity.username == self.settings.bootstrap_username,
            )
        )
        if existing:
            await AccessBootstrapService(self.session).ensure_admin(existing)
            await self.session.commit()
            return
        await self.session.rollback()
        digest = await asyncio.to_thread(
            self.passwords.hash, self.settings.bootstrap_password.get_secret_value()
        )
        await InitialAdministrator(self.session, self.settings.bootstrap_tenant_id).create(
            self.settings.bootstrap_username, digest
        )
        await self.session.commit()

    async def login(self, command: LoginCommand) -> dict[str, object]:
        """非浏览器兼容调用仍使用真实sid；MFA未完成时不会返回业务令牌。"""
        result = await SessionService(self.session, self.settings).login(command)
        if isinstance(result, SessionGrant):
            return {
                "access_token": result.response.access_token,
                "token_type": "bearer",
                "user": result.response.user,
                "expires_in": result.response.expires_in,
                "session_expires_at": result.response.session_expires_at,
            }
        return result.model_dump()

    async def _console_state(
        self, claims: ConsoleClaims
    ) -> tuple[Identity, AuthSession | None, int | None, datetime]:
        """正式 AsyncSession 一次读取会话、因子与数据库时间，兼容仅提供 scalar 的旧读取端。"""
        if hasattr(self.session, "execute"):
            # sid、账号与当前因子在同一语句快照读取，不能沿用本会话缓存的旧授权。
            record = (
                await self.session.execute(
                    select(Identity, AuthSession, MfaFactor.id, func.utc_timestamp(6))
                    .options(defer(Identity.password_hash))
                    .outerjoin(
                        AuthSession,
                        and_(
                            AuthSession.uid == claims.sid,
                            AuthSession.identity_id == Identity.id,
                            AuthSession.tenant_id == Identity.tenant_id,
                        ),
                    )
                    .outerjoin(
                        MfaFactor,
                        and_(
                            MfaFactor.identity_id == Identity.id,
                            MfaFactor.enabled.is_(True),
                        ),
                    )
                    .where(
                        Identity.uid == claims.sub,
                        Identity.tenant_id == self.settings.bootstrap_tenant_id,
                    )
                    .execution_options(populate_existing=True)
                )
            ).one_or_none()
            if record is None:
                raise DomainError("UNAUTHENTICATED", "会话已失效", 401)
            return record[0], record[1], record[2], record[3]

        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.uid == claims.sub, Identity.tenant_id == self.settings.bootstrap_tenant_id
            )
            .execution_options(populate_existing=True)
        )
        if identity is None:
            raise DomainError("UNAUTHENTICATED", "会话已失效", 401)
        login = await self.session.scalar(
            select(AuthSession)
            .where(
                AuthSession.uid == claims.sid,
                AuthSession.identity_id == identity.id,
                AuthSession.tenant_id == identity.tenant_id,
            )
            .execution_options(populate_existing=True)
        )
        factor = await self.session.scalar(
            select(MfaFactor.id).where(
                MfaFactor.identity_id == identity.id, MfaFactor.enabled.is_(True)
            )
        )
        return identity, login, factor, await database_now(self.session)

    async def authenticate(self, token: str, *, allow_enrollment: bool = False) -> Actor:
        """只认证可信部署租户；逐次验证sid、epoch、因子和当前授权。"""
        if len(token) > AuthLimits.TOKEN_BYTES:
            raise DomainError("UNAUTHENTICATED", "登录已失效", 401)
        identity: Identity | None = None
        now: datetime
        factor_enabled: int | None = None
        auth_session: AuthSession | None = None
        expires: datetime | None = None
        if token.startswith("agp_"):
            if not self.settings.legacy_api_keys_enabled:
                raise DomainError("UNAUTHENTICATED", "旧服务密钥已停用", 401)
            credential = (
                await self.session.execute(
                    select(Identity, func.utc_timestamp(6))
                    .options(defer(Identity.password_hash))
                    .join(ApiKey, Identity.id == ApiKey.identity_id)
                    .where(
                        ApiKey.token_hash == hashlib.sha256(token.encode()).hexdigest(),
                        ApiKey.enabled.is_(True),
                        Identity.tenant_id == self.settings.bootstrap_tenant_id,
                    )
                    .execution_options(populate_existing=True)
                )
            ).one_or_none()
            if credential is None:
                raise DomainError("UNAUTHENTICATED", "登录已失效或身份已停用", 401)
            identity, now = credential
            if identity and (
                identity.kind != "service" or identity.service_purpose == "application"
            ):
                identity = None
        else:
            try:
                header = jwt.get_unverified_header(token)
            except jwt.InvalidTokenError:
                raise DomainError("UNAUTHENTICATED", "登录已失效", 401) from None
            if header.get("alg") == "HS256" and self.settings.legacy_jwt_enabled:
                try:
                    claims = jwt.decode(
                        token,
                        self.settings.secret_key.get_secret_value(),
                        algorithms=["HS256"],
                        issuer="agent-platform",
                        audience="agent-platform-api",
                        options={"require": ["sub", "exp", "iat"]},
                    )
                    legacy = (
                        await self.session.execute(
                            select(Identity, MfaFactor.id, func.utc_timestamp(6))
                            .options(defer(Identity.password_hash))
                            .outerjoin(
                                MfaFactor,
                                and_(
                                    MfaFactor.identity_id == Identity.id,
                                    MfaFactor.enabled.is_(True),
                                ),
                            )
                            .where(
                                Identity.uid == parse_public_uid(claims["sub"]),
                                Identity.tenant_id == self.settings.bootstrap_tenant_id,
                            )
                            .execution_options(populate_existing=True)
                        )
                    ).one_or_none()
                    if legacy is None:
                        raise DomainError("UNAUTHENTICATED", "登录已失效", 401)
                    identity, factor_enabled, now = legacy
                    expires = datetime.fromtimestamp(claims["exp"], UTC).replace(tzinfo=None)
                except (jwt.InvalidTokenError, ValueError, TypeError):
                    raise DomainError("UNAUTHENTICATED", "登录已失效", 401) from None
                if factor_enabled is not None:
                    identity = None
            else:
                claims_view = ConsoleTokens(self.settings).decode(token)
                identity, auth_session, factor_enabled, now = await self._console_state(claims_view)
                if (
                    identity is None
                    or auth_session is None
                    or auth_session.revoked_at
                    or auth_session.effective_expires_at <= now
                    or identity.credential_epoch != claims_view.epoch
                    or auth_session.credential_epoch != identity.credential_epoch
                ):
                    raise DomainError("UNAUTHENTICATED", "会话已失效", 401)
                expires = min(
                    datetime.fromtimestamp(claims_view.exp, UTC).replace(tzinfo=None),
                    auth_session.effective_expires_at,
                )
            if identity and (identity.kind != "human" or identity.credential_state != "READY"):
                identity = None
        if (
            identity is None
            or not identity.enabled
            or identity.tenant_id != self.settings.bootstrap_tenant_id
        ):
            raise DomainError("UNAUTHENTICATED", "登录已失效或身份已停用", 401)
        if identity.locked_until is not None and identity.locked_until > now:
            raise DomainError("UNAUTHENTICATED", "账号当前不可认证", 401)
        actor = await AuthorizationReader(self.session).actor(identity)
        if identity.kind == "human":
            if auth_session is None:
                raise DomainError("MFA_REQUIRED", "请先完成第二因素绑定和验证", 403)
            level = auth_session.access_level(
                factor_enabled=factor_enabled is not None,
                local_dev_skip_mfa=self.settings.local_dev_skip_mfa,
            )
            if level is SessionAccess.INVALID:
                raise DomainError("UNAUTHENTICATED", "会话未完成当前认证要求", 401)
            if level is SessionAccess.ENROLLMENT:
                if not allow_enrollment:
                    raise DomainError("MFA_REQUIRED", "请先完成第二因素绑定和验证", 403)
                actor = actor.model_copy(update={"permissions": frozenset(), "is_admin": False})
        return actor.model_copy(
            update={
                "session_id": auth_session.uid if auth_session else None,
                "auth_time": auth_session.auth_time if auth_session else None,
                "auth_methods": frozenset(auth_session.auth_methods)
                if auth_session
                else frozenset(),
                "token_expires_at": expires,
            }
        )

    async def create(self, command: CreateIdentityCommand, actor: Actor) -> Actor:
        """租户管理员创建账号，服务身份无交互审核能力。"""
        actor.require(Permission.IDENTITY_MANAGE)
        if command.kind == "human":
            raise DomainError(
                "ACCOUNT_INVITATION_REQUIRED", "新人工账号请使用受管理开通与激活流程", 403
            )
        if command.password is not None:
            raise DomainError("SERVICE_PASSWORD_FORBIDDEN", "新服务身份只能使用专用凭据", 422)
        if Permission.REVIEW in command.permissions:
            raise DomainError("HUMAN_REVIEW_REQUIRED", "服务身份不能持有人工审核权限")
        if command.permissions & AuthorizationReader.SERVICE_FORBIDDEN:
            raise DomainError(
                "SERVICE_ADMIN_PERMISSION_FORBIDDEN", "服务身份不能持有人工管理权限", 403
            )
        if not command.permissions.issubset(actor.permissions):
            raise DomainError("FORBIDDEN", "不能签发超出本人当前权限的内部服务身份", 403)
        identity = Identity(
            tenant_id=actor.tenant_id,
            username=command.username,
            kind=command.kind,
            is_admin=False,
            authz_mode=AuthorizationMode.LEGACY,
            service_purpose="internal",
            permissions=sorted(command.permissions),
            password_hash=await asyncio.to_thread(self.passwords.hash, command.password)
            if command.password
            else None,
        )
        self.session.add(identity)
        await self.session.flush()
        record_audit(
            self.session,
            actor,
            AuditEvent(action="security.identity.created", resource_id=identity.uid),
        )
        await self.session.commit()
        return self.actor(identity)

    async def issue_key(self, identity_id: str, actor: Actor) -> dict[str, str]:
        """为同租户服务身份签发新 key；明文仅此次返回。"""
        actor.require(Permission.IDENTITY_MANAGE)
        identity = await self.session.scalar(
            select(Identity).where(
                Identity.uid == parse_public_uid(identity_id), Identity.tenant_id == actor.tenant_id
            )
        )
        if (
            identity is None
            or identity.kind != "service"
            or identity.service_purpose == "application"
        ):
            raise DomainError("NOT_FOUND", "服务身份不存在", 404)
        token = "agp_" + secrets.token_urlsafe(32)
        key = ApiKey(identity_id=identity.id, token_hash=hashlib.sha256(token.encode()).hexdigest())
        self.session.add(key)
        await self.session.flush()
        record_audit(
            self.session,
            actor,
            AuditEvent(action="security.credentials.issued", resource_id=key.uid),
        )
        await self.session.commit()
        return {"id": key.uid, "api_key": token}
