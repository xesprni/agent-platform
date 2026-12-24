"""人工认证用例：强制第二因素、账号失败锁定及受限绑定会话。"""

import secrets
from datetime import datetime, timedelta
from typing import Never

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.bootstrap.upsert import ensure_rows
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.challenges import ChallengeService
from agent_platform.modules.identity.constants import (
    ConsoleSessionError,
    CredentialState,
    IdentityKind,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import Actor, LoginCommand
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    AuthMethod,
    ChallengePurpose,
    ChangePasswordCommand,
    ConfirmEnrollmentCommand,
    DisableFactorCommand,
    FactorProof,
    LoginComplete,
    LoginMetadata,
    MfaRequired,
    ReauthenticateCommand,
    ReauthenticationPurpose,
    RecoverMfaCommand,
    RevocationHandler,
    SessionAccess,
    SessionGrant,
    SessionRevocation,
    SessionUser,
    SetPasswordCommand,
    VerifyMfaCommand,
)
from agent_platform.modules.identity.session_models import (
    AuthSession,
    AuthThrottle,
    FactorRecoveryCode,
    IdentityChallenge,
    MfaEnrollment,
    MfaFactor,
    RefreshCredential,
)
from agent_platform.modules.identity.tokens import ConsoleTokens, opaque_digest
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import request_trace_id


class SessionService:
    """不与其他未提交写入共享调用；锁顺序为身份、会话、凭据、因子。"""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        on_revoke: RevocationHandler | None = None,
    ) -> None:
        self._on_revoke = on_revoke
        self._revoked: set[SessionRevocation] = set()
        self.session, self.settings = session, settings
        self.passwords = PasswordAuthenticator(settings)
        self.tokens = ConsoleTokens(settings)
        self.otp = OtpProvider(settings)

    @staticmethod
    def invalid() -> DomainError:
        """账号不存在、停用和密码错误不区分。"""
        return DomainError("INVALID_CREDENTIALS", "认证信息无效或已失效", 401)

    def event(
        self,
        identity: Identity | None,
        action: str,
        resource: str = "",
        *,
        outcome: str = "success",
    ) -> None:
        """审计只记安全动作与结果，不记录凭据、OTP或客户端原文。"""
        self.session.add(
            AuditRecord(
                tenant_id=identity.tenant_id if identity else self.settings.bootstrap_tenant_id,
                actor_id=identity.id if identity else None,
                action=action,
                resource_id=resource,
                category="security",
                trace_id=request_trace_id.get(),
                outcome=outcome,
                payload={},
            )
        )

    async def commit(self) -> None:
        """提交响应丢失表示结果未知；客户端不得重放秘密签发或消费。"""
        pending, self._revoked = self._revoked, set()
        try:
            await self.session.commit()
        except SQLAlchemyError:
            await self.session.rollback()
            raise DomainError(
                "AUTH_RESULT_UNKNOWN", "认证提交结果未知，请重新登录核验", 503
            ) from None

        # 只在数据库确认提交并释放行锁后回收进程内资源，不能在持锁期间等待外部进程。
        if self._on_revoke:
            for target in pending:
                await self._on_revoke(target)

    async def throttle(self, account: str, source: str | None) -> None:
        """两个数据库窗口跨进程原子预留；并发满额先拒绝再散列。"""
        now = await database_now(self.session)
        allowed = True
        # 所有请求按同一顺序锁定账号、来源的缺失范围和已有行，防止首次登录交叉升级锁。
        limits = {
            opaque_digest(f"{self.settings.bootstrap_tenant_id}:{kind}:{value}"): maximum
            for kind, value, maximum in (
                ("account", account, self.settings.auth_account_attempts),
                ("source", source or "internal", self.settings.auth_source_attempts),
            )
        }
        keys = sorted(limits)
        await ensure_rows(
            self.session,
            AuthThrottle.bucket_hash,
            [{"bucket_hash": key, "window_start": now, "attempts": 0} for key in keys],
        )
        buckets = (
            await self.session.scalars(
                select(AuthThrottle)
                .where(AuthThrottle.bucket_hash.in_(keys))
                .order_by(AuthThrottle.bucket_hash)
                .with_for_update()
            )
        ).all()
        if len(buckets) != len(keys):
            raise RuntimeError("认证预算未建立")
        for bucket in buckets:
            maximum = limits[bucket.bucket_hash]
            if bucket.window_start <= now - timedelta(seconds=self.settings.auth_window_seconds):
                bucket.window_start, bucket.attempts = now, 0
            bucket.attempts += 1
            allowed = allowed and bucket.attempts <= maximum
        # 每次最多回收50个旧窗口，避免随机用户名形成无限永久状态。
        stale = (
            await self.session.scalars(
                select(AuthThrottle.bucket_hash)
                .where(
                    AuthThrottle.window_start
                    < now - timedelta(seconds=self.settings.auth_window_seconds * 2)
                )
                .limit(50)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if stale:
            await self.session.execute(
                delete(AuthThrottle).where(AuthThrottle.bucket_hash.in_(stale))
            )
        await self.commit()
        if not allowed:
            raise DomainError("AUTH_RATE_LIMITED", "认证尝试过多，请稍后重试", 429)

    async def _identity(self, internal_id: int) -> Identity:
        """人工认证只锁当前部署身份；不用于Worker接受快照的可信租户读取。"""
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == internal_id,
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            identity is None
            or not identity.enabled
            or identity.kind != "human"
            or identity.credential_state != CredentialState.READY
            or (identity.locked_until is not None and identity.locked_until > now)
        ):
            raise self.invalid()
        if identity.locked_until is not None:
            identity.locked_until = None
            self.event(None, "auth.account.unlock.expired", identity.uid)
        return identity

    async def authentication_failed(self, identity: Identity, now: datetime) -> None:
        """调用方已锁身份；密码/OTP共用窗口，第3次失败撤销全部会话与挑战。

        失败状态由调用用例在抛出401前提交，不能被请求回滚擦除。计数在当前策略要求
        的完整登录后清零；签发受限绑定会话及刷新挑战保留原计数。
        """
        start = identity.auth_failure_window_start
        if start is None or start <= now - timedelta(seconds=AuthLimits.FAILURE_WINDOW_SECONDS):
            identity.auth_failure_window_start, identity.auth_failure_count = now, 0
        identity.auth_failure_count += 1
        if identity.auth_failure_count >= AuthLimits.FAILURE_LIMIT:
            identity.locked_until = now + timedelta(seconds=AuthLimits.LOCK_SECONDS)
            await self.revoke_all(identity, now)
            self.event(identity, "auth.account.locked", identity.uid, outcome="rejected")

    async def _factor(self, identity: Identity) -> MfaFactor | None:
        return await self.session.scalar(
            select(MfaFactor)
            .where(
                MfaFactor.identity_id == identity.id,
                MfaFactor.tenant_id == identity.tenant_id,
                MfaFactor.enabled.is_(True),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def _proof(
        self,
        identity: Identity,
        proof: FactorProof,
        now: datetime,
        *,
        allow_enrollment: bool = False,
    ) -> list[str] | None:
        """验证并消费有效因子；仅首次绑定可在尚无因子时使用已验证的密码。"""
        factor = await self._factor(identity)
        if factor is None:
            if allow_enrollment:
                return [AuthMethod.PASSWORD]
            raise DomainError("MFA_REQUIRED", "请先完成第二因素绑定和验证", 403)
        return await self._consume_factor(factor, proof, now)

    async def _consume_factor(
        self, factor: MfaFactor, proof: FactorProof, now: datetime
    ) -> list[str] | None:
        """验证已锁定因子的动态码或恢复码。消费成功由调用方与业务操作一起提交。"""
        if proof.code:
            step = self.otp.verify(factor.encrypted_secret, proof.code, now, factor.last_used_step)
            if step is not None:
                factor.last_used_step = step
                return [AuthMethod.PASSWORD, AuthMethod.TOTP]
        elif proof.recovery_code:
            code = await self.session.scalar(
                select(FactorRecoveryCode)
                .where(
                    FactorRecoveryCode.factor_id == factor.id,
                    FactorRecoveryCode.code_hash == opaque_digest(proof.recovery_code),
                    FactorRecoveryCode.consumed_at.is_(None),
                )
                .with_for_update()
            )
            if code is not None:
                code.consumed_at = now
                return [AuthMethod.PASSWORD, AuthMethod.RECOVERY_CODE]
        return None

    async def _new_session(
        self,
        identity: Identity,
        methods: list[str],
        metadata: LoginMetadata,
        *,
        continuing: AuthSession | None = None,
    ) -> SessionGrant:
        """签发会话。延续已有会话时保留失败计数、固定截止和最近一次真实认证时间。"""
        from agent_platform.modules.identity.access_service import SecurityPolicyService

        enrollment_only = methods == [AuthMethod.PASSWORD]
        if not enrollment_only and continuing is None:
            identity.auth_failure_count = 0
            identity.auth_failure_window_start = None
        now = await database_now(self.session)
        policy = await SecurityPolicyService(self.session, self.settings).current(
            identity.tenant_id
        )
        expires = now + timedelta(
            seconds=min(policy.refresh_token_seconds, policy.session_absolute_seconds)
        )
        if enrollment_only:
            # 未绑定用户的受限会话与绑定挑战同样最多五分钟，不能长时间保留密码阶段身份。
            expires = min(expires, now + timedelta(seconds=AuthLimits.CHALLENGE_SECONDS))
        if continuing is not None:
            expires = min(expires, continuing.effective_expires_at)
        active = (
            await self.session.scalars(
                select(AuthSession)
                .where(
                    AuthSession.identity_id == identity.id,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > now,
                )
                .order_by(AuthSession.id)
                .with_for_update()
            )
        ).all()
        for old in active[: max(0, len(active) - AuthLimits.MAX_SESSIONS + 1)]:
            old.revoked_at = now
            self._revoked.add(SessionRevocation(identity.tenant_id, identity.id, old.uid))
        row = AuthSession(
            uid=new_id(),
            tenant_id=identity.tenant_id,
            identity_id=identity.id,
            credential_epoch=identity.credential_epoch,
            auth_time=continuing.auth_time if continuing is not None else now,
            auth_methods=methods,
            created_at=now,
            last_seen_at=now,
            expires_at=expires,
            ip=metadata.ip,
            user_agent=metadata.user_agent,
        )
        self.session.add(row)
        await self.session.flush()
        grant = await self._grant(
            identity,
            row,
            0,
            now,
            min(policy.access_token_seconds, self.settings.access_token_seconds),
        )
        if continuing is None:
            identity.last_login_at = now
            self.event(identity, "auth.login", row.uid)
        return grant

    async def _grant(
        self,
        identity: Identity,
        row: AuthSession,
        generation: int,
        now: datetime,
        access_seconds: int | None = None,
    ) -> SessionGrant:
        enabled_factor = await self.session.scalar(
            select(MfaFactor.id).where(
                MfaFactor.identity_id == identity.id, MfaFactor.enabled.is_(True)
            )
        )
        level = row.access_level(
            factor_enabled=enabled_factor is not None,
            local_dev_skip_mfa=self.settings.local_dev_skip_mfa,
        )
        if level is SessionAccess.INVALID:
            raise self.invalid()
        session_deadline = row.effective_expires_at
        expires = min(
            session_deadline,
            now + timedelta(seconds=access_seconds or self.settings.access_token_seconds),
        )
        token = self.tokens.encode(
            ConsoleTokens.claims(
                sub=identity.uid,
                sid=row.uid,
                epoch=identity.credential_epoch,
                now=now,
                expires=expires,
            )
        )
        refresh = secrets.token_urlsafe(48)
        self.session.add(
            RefreshCredential(
                session_id=row.id,
                generation=generation,
                token_hash=opaque_digest(refresh),
                issued_at=now,
                expires_at=session_deadline,
            )
        )
        actor = await AuthorizationReader(self.session).actor(identity)
        actor = actor.model_copy(
            update={
                "session_id": row.uid,
                "auth_time": row.auth_time,
                "auth_methods": frozenset(row.auth_methods),
                "token_expires_at": expires,
            }
        )
        if level is SessionAccess.ENROLLMENT:
            # 此JWT仅用于本人绑定/确认、读取自身摘要与退出，普通Actor依赖一律拒绝。
            actor = actor.model_copy(update={"permissions": frozenset(), "is_admin": False})
        user = SessionUser(
            **actor.model_dump(),
            internal_id=actor.internal_id,
            session_id=row.uid,
            auth_time=row.auth_time,
            auth_methods=frozenset(row.auth_methods),
            token_expires_at=expires,
            mfa_enabled=enabled_factor is not None,
            mfa_required=row.requires_login_mfa,
            session_expires_at=session_deadline,
        )
        return SessionGrant(
            response=LoginComplete(
                access_token=token,
                user=user,
                expires_in=max(0, int((expires - now).total_seconds())),
                session_expires_at=session_deadline,
            ),
            refresh_token=refresh,
        )

    async def login(
        self, command: LoginCommand, metadata: LoginMetadata | None = None
    ) -> SessionGrant | MfaRequired:
        """仅当前部署登录；密码验证不持有连接，锁内复核摘要、epoch和状态。"""
        if command.tenant_id != self.settings.bootstrap_tenant_id:
            raise self.invalid()
        metadata = metadata or LoginMetadata()
        await self.throttle(f"{command.tenant_id}:{command.username}", metadata.ip)
        identity = await self.session.scalar(
            select(Identity).where(
                Identity.tenant_id == command.tenant_id, Identity.username == command.username
            )
        )
        internal_id = identity.id if identity else None
        digest = identity.password_hash if identity else None
        epoch = identity.credential_epoch if identity else None
        await self.session.rollback()
        valid = await self.passwords.verify(command.password, digest)
        if not valid or internal_id is None:
            if internal_id is not None:
                rejected_identity = await self._identity(internal_id)
                await self.authentication_failed(
                    rejected_identity, await database_now(self.session)
                )
            self.event(None, "auth.login", outcome="rejected")
            await self.commit()
            raise self.invalid()
        identity = await self._identity(internal_id)
        if identity.password_hash != digest or identity.credential_epoch != epoch:
            raise self.invalid()
        if self.settings.local_dev_skip_mfa:
            password_method = AuthMethod.LOCAL_PASSWORD
        elif await self._factor(identity):
            challenge = await ChallengeService(self.session, self.settings).issue(
                identity, ChallengePurpose.MFA_LOGIN
            )
            await self.commit()
            return MfaRequired(challenge_token=challenge.token, expires_at=challenge.expires_at)
        else:
            password_method = AuthMethod.PASSWORD
        result = await self._new_session(identity, [password_method], metadata)
        await self.commit()
        return result

    async def verify_mfa(self, command: VerifyMfaCommand, metadata: LoginMetadata) -> SessionGrant:
        """密码挑战最多三次；错误计数先提交再报告，OTP与挑战原子消费。"""
        await self.throttle(opaque_digest(command.challenge_token), metadata.ip)
        candidate = await self.session.scalar(
            select(IdentityChallenge).where(
                IdentityChallenge.token_hash == opaque_digest(command.challenge_token),
                IdentityChallenge.tenant_id == self.settings.bootstrap_tenant_id,
            )
        )
        if candidate is None:
            raise self.invalid()
        identity = await self._identity(candidate.identity_id)
        challenge = await self.session.scalar(
            select(IdentityChallenge)
            .where(
                IdentityChallenge.id == candidate.id,
                IdentityChallenge.identity_id == identity.id,
                IdentityChallenge.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            challenge is None
            or challenge.purpose != ChallengePurpose.MFA_LOGIN
            or challenge.consumed_at
            or challenge.expires_at <= now
            or challenge.remaining_attempts <= 0
            or challenge.credential_epoch != identity.credential_epoch
            or await self._factor(identity) is None
        ):
            raise self.invalid()
        challenge.remaining_attempts -= 1
        methods = await self._proof(identity, command, now)
        if methods is None:
            await self.authentication_failed(identity, now)
            self.event(identity, "auth.mfa.verify", outcome="rejected")
            await self.commit()
            raise self.invalid()
        challenge.consumed_at = now
        result = await self._new_session(identity, methods, metadata)
        await self.commit()
        return result

    async def require_session(self, actor: Actor) -> tuple[Identity, AuthSession]:
        """敏感会话操作只允许真正human sid，不接受旧JWT或service key。"""
        identity = await self._identity(actor.internal_id)
        row = await self.session.scalar(
            select(AuthSession)
            .where(
                AuthSession.uid == parse_public_uid(actor.session_id or ""),
                AuthSession.identity_id == identity.id,
                AuthSession.tenant_id == actor.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            row is None
            or row.revoked_at
            or row.effective_expires_at <= now
            or row.credential_epoch != identity.credential_epoch
            or not row.permits_login_mode(local_dev_skip_mfa=self.settings.local_dev_skip_mfa)
        ):
            raise self.invalid()
        return identity, row

    async def lock_current_actor(self, actor: Actor) -> Actor:
        """耗时 I/O 后按身份、会话、因子顺序锁定并重新授权，锁保留到调用方短事务结束。"""
        identity, row = await self.require_session(actor)
        factor = await self._factor(identity)
        now = await database_now(self.session)
        if (
            actor.id != identity.uid
            or actor.tenant_id != identity.tenant_id
            or actor.token_expires_at is None
            or actor.token_expires_at <= now
            or row.effective_expires_at <= now
            or row.access_level(
                factor_enabled=factor is not None,
                local_dev_skip_mfa=self.settings.local_dev_skip_mfa,
            )
            != SessionAccess.FULL
        ):
            raise self.invalid()
        current = await AuthorizationReader(self.session).actor(identity)
        return current.model_copy(update={"permissions": actor.permissions & current.permissions})

    async def refresh(self, token: str, metadata: LoginMetadata | None = None) -> SessionGrant:
        """只消费当前部署的单代刷新；跨部署拒绝不能触发原会话重放撤销。"""
        if not 32 <= len(token) <= 128:
            raise self.invalid()
        candidate = await self.session.scalar(
            select(RefreshCredential)
            .join(AuthSession, AuthSession.id == RefreshCredential.session_id)
            .join(Identity, Identity.id == AuthSession.identity_id)
            .where(
                RefreshCredential.token_hash == opaque_digest(token),
                AuthSession.tenant_id == self.settings.bootstrap_tenant_id,
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
            )
        )
        parent = await self.session.get(AuthSession, candidate.session_id) if candidate else None
        if parent is None or candidate is None:
            raise self.invalid()
        parent_id, identity_id, candidate_id, parent_uid = (
            parent.id,
            parent.identity_id,
            candidate.id,
            parent.uid,
        )
        await self.throttle(f"refresh:{parent_uid}", metadata.ip if metadata else None)
        identity = await self._identity(identity_id)
        row = await self.session.scalar(
            select(AuthSession)
            .where(
                AuthSession.id == parent_id,
                AuthSession.identity_id == identity.id,
                AuthSession.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        credential = await self.session.scalar(
            select(RefreshCredential)
            .where(
                RefreshCredential.id == candidate_id,
                RefreshCredential.session_id == parent_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if row is None or credential is None:
            raise self.invalid()
        if credential.consumed_at:
            row.revoked_at = now
            self._revoked.add(SessionRevocation(identity.tenant_id, identity.id, row.uid))
            self.event(identity, "auth.refresh.replay", row.uid, outcome="rejected")
            await self.commit()
            raise self.invalid()
        if (
            row.revoked_at
            or row.effective_expires_at <= now
            or credential.expires_at <= now
            or row.credential_epoch != identity.credential_epoch
            or not row.permits_login_mode(local_dev_skip_mfa=self.settings.local_dev_skip_mfa)
        ):
            raise self.invalid()
        from agent_platform.modules.identity.access_service import SecurityPolicyService

        policy = await SecurityPolicyService(self.session, self.settings).current(
            identity.tenant_id
        )
        result = await self._grant(
            identity,
            row,
            credential.generation + 1,
            now,
            min(policy.access_token_seconds, self.settings.access_token_seconds),
        )
        credential.consumed_at = now
        self.event(identity, "auth.refresh", row.uid)
        await self.commit()
        return result

    async def revoke_all(self, identity: Identity, now: datetime) -> None:
        """调用方锁身份；epoch、会话和挑战同时失效，保留历史事实。"""
        identity.credential_epoch += 1
        self._revoked.add(SessionRevocation(identity.tenant_id, identity.id, None))
        await self.session.execute(
            update(AuthSession)
            .where(AuthSession.identity_id == identity.id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await self.session.execute(
            update(IdentityChallenge)
            .where(
                IdentityChallenge.identity_id == identity.id,
                IdentityChallenge.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        await self.session.execute(
            update(MfaEnrollment)
            .where(MfaEnrollment.identity_id == identity.id, MfaEnrollment.consumed_at.is_(None))
            .values(consumed_at=now)
        )

    def _revoke_session(self, identity: Identity, row: AuthSession, now: datetime) -> None:
        """调用者已锁定所属身份和会话；撤销及安全事件由同一短事务提交。"""
        row.revoked_at = now
        self._revoked.add(SessionRevocation(identity.tenant_id, identity.id, row.uid))
        self.event(identity, "auth.logout", row.uid)

    async def logout_with_refresh(self, token: str) -> None:
        """仅撤销部署租户内当前Cookie所属会话，不创建Actor或返回任何登录能力。

        HTTP调用方必须先验证精确Origin和绑定该Cookie的CSRF。当前未消费代才是
        有效撤销证明；未知、过期或迟到的旧代幂等结束，由适配层清Cookie。锁顺序
        与刷新一致：身份、会话、凭据，防止并发刷新后旧代撤销新认证状态。
        """
        if not 32 <= len(token) <= 128:
            return
        token_hash = opaque_digest(token)
        candidate = (
            await self.session.execute(
                select(RefreshCredential.id, AuthSession.id, Identity.id)
                .join(AuthSession, AuthSession.id == RefreshCredential.session_id)
                .join(Identity, Identity.id == AuthSession.identity_id)
                .where(
                    RefreshCredential.token_hash == token_hash,
                    AuthSession.tenant_id == self.settings.bootstrap_tenant_id,
                    Identity.tenant_id == self.settings.bootstrap_tenant_id,
                    Identity.kind == IdentityKind.HUMAN,
                )
            )
        ).one_or_none()
        if candidate is None:
            await self.session.rollback()
            return
        credential_id, session_id, identity_id = candidate
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == identity_id,
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
                Identity.kind == IdentityKind.HUMAN,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        row = await self.session.scalar(
            select(AuthSession)
            .where(
                AuthSession.id == session_id,
                AuthSession.identity_id == identity_id,
                AuthSession.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        credential = await self.session.scalar(
            select(RefreshCredential)
            .where(
                RefreshCredential.id == credential_id,
                RefreshCredential.session_id == session_id,
                RefreshCredential.token_hash == token_hash,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            identity is None
            or row is None
            or credential is None
            or row.revoked_at is not None
            or row.expires_at <= now
            or credential.expires_at <= now
            or credential.consumed_at is not None
        ):
            await self.session.rollback()
            return
        self._revoke_session(identity, row, now)
        await self.commit()

    async def logout(
        self, actor: Actor, *, all_sessions: bool = False, session_uid: str | None = None
    ) -> None:
        """撤销仅本人会话；登出不取消已受理业务运行。"""
        identity, current = await self.require_session(actor)
        now = await database_now(self.session)
        if all_sessions:
            await self.revoke_all(identity, now)
            self.event(identity, "auth.logout", current.uid)
        elif session_uid:
            row = await self.session.scalar(
                select(AuthSession)
                .where(
                    AuthSession.uid == parse_public_uid(session_uid),
                    AuthSession.identity_id == identity.id,
                    AuthSession.tenant_id == actor.tenant_id,
                )
                .with_for_update()
            )
            if row is None:
                raise DomainError("NOT_FOUND", "会话不存在", 404)
            self._revoke_session(identity, row, now)
        else:
            self._revoke_session(identity, current, now)
        await self.commit()

    async def _verify_current_password(
        self, actor: Actor, password: str
    ) -> tuple[Identity, AuthSession, datetime]:
        """散列验证期间释放连接，再锁定身份和会话复核凭据代数。失败按认证窗口计数。"""
        await self.session.rollback()
        await self.throttle(actor.id, None)
        identity = await self.session.get(Identity, actor.internal_id)
        digest, epoch = (
            (identity.password_hash, identity.credential_epoch) if identity else (None, None)
        )
        await self.session.rollback()
        valid = await self.passwords.verify(password, digest)
        identity, row = await self.require_session(actor)
        if identity.password_hash != digest or identity.credential_epoch != epoch:
            raise self.invalid()
        now = await database_now(self.session)
        if not valid:
            await self._reject_reauthentication(identity, now)
        return identity, row, now

    async def _reject_reauthentication(self, identity: Identity, now: datetime) -> Never:
        """提交失败审计与可能触发的锁定，向调用方返回统一错误。"""
        await self.authentication_failed(identity, now)
        self.event(identity, "auth.reauthentication", outcome="rejected")
        locked = identity.locked_until is not None
        await self.commit()
        if locked:
            raise self.invalid()
        raise DomainError(
            ConsoleSessionError.REAUTHENTICATION_FAILED, "当前密码或验证因子不正确，请重新输入", 401
        )

    async def reauthenticate(
        self,
        actor: Actor,
        command: ReauthenticateCommand,
        *,
        purpose: ReauthenticationPurpose = ReauthenticationPurpose.SENSITIVE_ACTION,
    ) -> tuple[Identity, AuthSession]:
        """验证当前密码及用途所需的因子，成功的因子消费与认证时间由调用用例提交。"""
        identity, row, now = await self._verify_current_password(actor, command.password)
        password_session = row.is_local_password
        admin_password_change = (
            identity.is_admin and purpose is ReauthenticationPurpose.CHANGE_PASSWORD
        )
        if not password_session or admin_password_change:
            methods = await self._proof(
                identity, command, now, allow_enrollment=purpose is ReauthenticationPurpose.ENROLL
            )
            if methods is None:
                await self._reject_reauthentication(identity, now)
            # 本地会话的敏感操作独立消费证明，保持该会话的本机适用范围。
            if not password_session:
                row.auth_methods = methods
        row.auth_time = now
        return identity, row

    async def _password_digest(self, value: str, tenant_id: str) -> str:
        """只读取得当前策略后释放连接，再执行受控Argon2计算。"""
        if tenant_id != self.settings.bootstrap_tenant_id:
            raise self.invalid()
        from agent_platform.modules.identity.access_service import SecurityPolicyService

        policy = await SecurityPolicyService(self.session, self.settings).current(tenant_id)
        minimum = policy.password_min_length
        await self.session.rollback()
        if len(value) < minimum:
            raise DomainError("PASSWORD_POLICY", "新密码长度不符合安全策略", 422)
        return await self.passwords.hash(value)

    async def activity(self, actor: Actor) -> None:
        """仅按最小间隔记活动；不延长绝对截止或更新auth_time。"""
        _, row = await self.require_session(actor)
        now = await database_now(self.session)
        if row.last_seen_at <= now - timedelta(seconds=AuthLimits.SEEN_INTERVAL_SECONDS):
            row.last_seen_at = now
        await self.commit()

    async def change_password(self, actor: Actor, command: ChangePasswordCommand) -> None:
        """新摘要先计算；旧密码和因子验证后一次提交更新及全部撤销。"""
        await self.session.rollback()
        digest = await self._password_digest(command.new_password, actor.tenant_id)
        identity, _ = await self.reauthenticate(
            actor,
            ReauthenticateCommand(
                password=command.current_password,
                code=command.code,
                recovery_code=command.recovery_code,
            ),
            purpose=ReauthenticationPurpose.CHANGE_PASSWORD,
        )
        identity.password_hash = digest
        await self.revoke_all(identity, await database_now(self.session))
        self.event(identity, "auth.password.changed", identity.uid)
        await self.commit()

    async def set_password(self, command: SetPasswordCommand, purpose: ChallengePurpose) -> None:
        """激活/恢复凭据不授予登录且不关闭因子；一次消费和密码更新同事务。"""
        await self.throttle(opaque_digest(command.token), None)
        candidate = await self.session.scalar(
            select(IdentityChallenge).where(
                IdentityChallenge.token_hash == opaque_digest(command.token),
                IdentityChallenge.tenant_id == self.settings.bootstrap_tenant_id,
            )
        )
        candidate_id, identity_id = (
            (candidate.id, candidate.identity_id) if candidate else (None, None)
        )
        if identity_id is None:
            raise self.invalid()
        digest = await self._password_digest(
            command.new_password, self.settings.bootstrap_tenant_id
        )
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == identity_id,
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
        )
        challenge = await self.session.scalar(
            select(IdentityChallenge)
            .where(
                IdentityChallenge.id == candidate_id,
                IdentityChallenge.identity_id == identity_id,
                IdentityChallenge.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
        )
        now = await database_now(self.session)
        if (
            identity is None
            or not identity.enabled
            or identity.kind != "human"
            or challenge is None
            or challenge.purpose != purpose
            or challenge.consumed_at
            or challenge.expires_at <= now
            or challenge.credential_epoch != identity.credential_epoch
        ):
            raise self.invalid()
        identity.password_hash, identity.credential_state = digest, CredentialState.READY
        challenge.consumed_at = now
        await self.revoke_all(identity, now)
        self.event(identity, f"auth.{purpose}", identity.uid)
        await self.commit()

    async def recover_mfa(self, command: RecoverMfaCommand, metadata: LoginMetadata) -> None:
        """本人当前密码与受限恢复凭据共同消费；成功只关闭旧因子，不签发会话。

        密码计算不占数据库连接，随后锁内复核摘要和epoch。错误密码只扣除有限
        尝试次数；用途、期限和因子均校验后，消费、撤销与审计在同事务提交。
        """
        await self.throttle(opaque_digest(command.token), metadata.ip)
        candidate = await self.session.scalar(
            select(IdentityChallenge).where(
                IdentityChallenge.token_hash == opaque_digest(command.token),
                IdentityChallenge.tenant_id == self.settings.bootstrap_tenant_id,
            )
        )
        identity = await self.session.get(Identity, candidate.identity_id) if candidate else None
        identity_id, challenge_id, digest, epoch = (
            (identity.id, candidate.id, identity.password_hash, identity.credential_epoch)
            if identity is not None and candidate is not None
            else (None, None, None, None)
        )
        await self.session.rollback()
        valid = await self.passwords.verify(command.password, digest)
        if identity_id is None:
            raise self.invalid()
        identity = await self._identity(identity_id)
        challenge = await self.session.scalar(
            select(IdentityChallenge)
            .where(IdentityChallenge.id == challenge_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            identity.tenant_id != self.settings.bootstrap_tenant_id
            or challenge is None
            or challenge.purpose != ChallengePurpose.MFA_RECOVERY
            or challenge.tenant_id != identity.tenant_id
            or challenge.consumed_at is not None
            or challenge.expires_at <= now
            or challenge.remaining_attempts <= 0
            or challenge.credential_epoch != identity.credential_epoch
        ):
            raise self.invalid()
        factor = await self._factor(identity)
        if factor is None:
            raise self.invalid()
        challenge.remaining_attempts -= 1
        if not valid or identity.password_hash != digest or identity.credential_epoch != epoch:
            await self.authentication_failed(identity, now)
            self.event(None, "auth.mfa.recovery", identity.uid, outcome="rejected")
            await self.commit()
            raise self.invalid()
        factor.enabled = False
        await self.session.execute(
            delete(FactorRecoveryCode).where(FactorRecoveryCode.factor_id == factor.id)
        )
        challenge.consumed_at = now
        await self.revoke_all(identity, now)
        self.event(identity, "auth.mfa.recovered", identity.uid)
        await self.commit()

    async def _enrollment_session(
        self, actor: Actor, password: str | None
    ) -> tuple[Identity, AuthSession, MfaFactor | None]:
        """仅用于首次绑定。已有因子时拒绝覆盖，确认绑定时还会在身份锁内复核。"""
        if actor.is_admin:
            identity, current = await self.require_session(actor)
            factor = await self._factor(identity)
            level = current.access_level(
                factor_enabled=factor is not None,
                local_dev_skip_mfa=self.settings.local_dev_skip_mfa,
            )
            if not identity.is_admin or level is not SessionAccess.FULL:
                raise self.invalid()
            return identity, current, factor
        if password is None:
            raise DomainError("VALIDATION_ERROR", "请输入当前密码", 422)
        identity, current = await self.reauthenticate(
            actor,
            ReauthenticateCommand(password=password),
            purpose=ReauthenticationPurpose.ENROLL,
        )
        return identity, current, await self._factor(identity)

    async def enroll(self, actor: Actor, password: str | None = None) -> dict[str, str | datetime]:
        """开始绑定仅生成待确认因子，确认新因子的动态码后才能生效。"""
        identity, current, factor = await self._enrollment_session(actor, password)
        if factor is not None:
            raise DomainError("MFA_ALREADY_ENABLED", "请先关闭现有因子", 409)
        now = await database_now(self.session)
        await self.session.execute(
            update(MfaEnrollment)
            .where(MfaEnrollment.identity_id == identity.id, MfaEnrollment.consumed_at.is_(None))
            .values(consumed_at=now)
        )
        encrypted, secret, uri = self.otp.enroll(identity.username)
        expires = now + timedelta(seconds=AuthLimits.CHALLENGE_SECONDS)
        row = MfaEnrollment(
            uid=new_id(),
            tenant_id=identity.tenant_id,
            identity_id=identity.id,
            session_id=current.id,
            encrypted_secret=encrypted,
            credential_epoch=identity.credential_epoch,
            expires_at=expires,
        )
        self.session.add(row)
        await self.commit()
        return {
            "enrollment_id": row.uid,
            "secret": secret,
            "otpauth_uri": uri,
            "expires_at": expires,
        }

    async def confirm(
        self, actor: Actor, command: ConfirmEnrollmentCommand, metadata: LoginMetadata
    ) -> SessionGrant:
        """OTP确认后提升epoch、撤销全部旧状态，并给当次本人全新sid与一次恢复码。"""
        await self.session.rollback()
        await self.throttle(actor.id, metadata.ip)
        identity, current = await self.require_session(actor)
        row = await self.session.scalar(
            select(MfaEnrollment)
            .where(
                MfaEnrollment.uid == parse_public_uid(command.enrollment_id),
                MfaEnrollment.identity_id == identity.id,
                MfaEnrollment.session_id == current.id,
            )
            .with_for_update()
        )
        now = await database_now(self.session)
        if (
            row is None
            or row.consumed_at
            or row.expires_at <= now
            or row.remaining_attempts <= 0
            or row.credential_epoch != identity.credential_epoch
            or await self._factor(identity)
        ):
            raise self.invalid()
        row.remaining_attempts -= 1
        step = self.otp.verify(row.encrypted_secret, command.code, now, -1)
        if step is None:
            await self.authentication_failed(identity, now)
            self.event(identity, "auth.mfa.confirm", outcome="rejected")
            await self.commit()
            raise self.invalid()
        factor = await self.session.scalar(
            select(MfaFactor).where(MfaFactor.identity_id == identity.id).with_for_update()
        )
        if factor is None:
            factor = MfaFactor(
                tenant_id=identity.tenant_id,
                identity_id=identity.id,
                encrypted_secret=row.encrypted_secret,
                enabled=True,
                last_used_step=step,
            )
            self.session.add(factor)
        else:
            factor.encrypted_secret, factor.enabled, factor.last_used_step = (
                row.encrypted_secret,
                True,
                step,
            )
        await self.session.flush()
        await self.session.execute(
            delete(FactorRecoveryCode).where(FactorRecoveryCode.factor_id == factor.id)
        )
        codes = [secrets.token_urlsafe(18) for _ in range(AuthLimits.RECOVERY_COUNT)]
        self.session.add_all(
            [
                FactorRecoveryCode(factor_id=factor.id, code_hash=opaque_digest(code))
                for code in codes
            ]
        )
        row.consumed_at = now
        await self.revoke_all(identity, now)
        if current.is_local_password:
            # 本机发起的绑定不能将本机会话变为其他部署可接受的认证凭据。
            result = await self._new_session(
                identity, current.auth_methods, metadata, continuing=current
            )
        else:
            # 受限会话已重验当前密码，并在此确认了新验证器，现可发放完整会话。
            result = await self._new_session(
                identity, [AuthMethod.PASSWORD, AuthMethod.TOTP], metadata
            )
        result.response.recovery_codes = codes
        self.event(identity, "auth.mfa.enabled", identity.uid)
        await self.commit()
        return result

    async def disable(
        self, actor: Actor, command: DisableFactorCommand, metadata: LoginMetadata
    ) -> SessionGrant:
        """验证当前密码，在同一事务消费原验证器的证明、撤销旧会话并写审计。"""
        identity, current, now = await self._verify_current_password(actor, command.password)
        factor = await self._factor(identity)
        if factor is None:
            raise DomainError("MFA_NOT_ENABLED", "尚未启用MFA", 409)
        if await self._consume_factor(factor, command, now) is None:
            await self._reject_reauthentication(identity, now)
        current.auth_time = now
        factor.enabled = False
        await self.session.execute(
            delete(FactorRecoveryCode).where(FactorRecoveryCode.factor_id == factor.id)
        )
        await self.revoke_all(identity, now)
        method = AuthMethod.LOCAL_PASSWORD if current.is_local_password else AuthMethod.PASSWORD
        result = await self._new_session(identity, [method], metadata, continuing=current)
        self.event(identity, "auth.mfa.disabled", identity.uid)
        await self.commit()
        return result

    async def sessions(self, actor: Actor, offset: int, limit: int) -> dict[str, object]:
        """本人会话有界分页；公开投影不含内部键或刷新摘要。"""
        if actor.kind != "human" or actor.tenant_id != self.settings.bootstrap_tenant_id:
            raise self.invalid()
        predicate = (
            AuthSession.identity_id == actor.internal_id,
            AuthSession.tenant_id == actor.tenant_id,
        )
        total = await self.session.scalar(
            select(func.count()).select_from(AuthSession).where(*predicate)
        )
        rows = (
            await self.session.scalars(
                select(AuthSession)
                .where(*predicate)
                .order_by(AuthSession.id.desc())
                .offset(offset)
                .limit(limit)
            )
        ).all()
        return {
            "total": total or 0,
            "items": [
                {
                    "id": row.uid,
                    "created_at": row.created_at,
                    "last_seen_at": row.last_seen_at,
                    "expires_at": row.expires_at,
                    "is_current": row.uid == actor.session_id,
                    "user_agent": row.user_agent,
                    "ip": row.ip,
                    "revoked_at": row.revoked_at,
                }
                for row in rows
            ],
        }
