"""人工账号管理：激活、固定类型变更及启停恢复均在安全锚点锁内提交。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_guard import (
    AccessGuard,
    request_digest,
    require_revision,
)
from agent_platform.modules.identity.access_models import (
    AccessOperation,
    TenantSecurityPolicy,
)
from agent_platform.modules.identity.access_schemas import (
    AccountAction,
    AccountCreated,
    AccountMfaRecovery,
    AccountReset,
    AccountView,
    AssignAccountRoles,
    CreateAccount,
    DeploymentMfaRecoveryCommand,
    ResetAccountPassword,
    UpdateAccount,
)
from agent_platform.modules.identity.account_reader import AccountReader
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.challenges import ChallengePurpose, ChallengeService
from agent_platform.modules.identity.constants import (
    AccountAuditAction,
    AuthorizationMode,
    CredentialState,
    IdentityKind,
    MfaRecoverySource,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.identity.session_contracts import RevocationHandler, SessionRevocation
from agent_platform.modules.identity.session_models import MfaFactor
from agent_platform.modules.identity.session_service import SessionService
from agent_platform.shared.contracts import DomainError


class AccountService:
    """写用例只面向人工账号；service不能通过此模块获得人工认证能力。"""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        on_revoke: RevocationHandler | None = None,
    ) -> None:
        self._on_revoke = on_revoke
        self.session = session
        self.settings = settings
        self.guard = AccessGuard(session, local_dev_skip_mfa=settings.local_dev_skip_mfa)

    async def create(self, command: CreateAccount, actor: Actor) -> AccountCreated:
        """新人工账号为INVITED；类型、受限挑战、审计与防重原子创建。"""
        await self.guard.lock(actor, Permission.ACCOUNTS_MANAGE)
        identity = Identity(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            username=command.username,
            display_name=command.display_name,
            kind=IdentityKind.HUMAN,
            permissions=[],
            authz_mode=AuthorizationMode.SIMPLE,
            is_admin=command.is_admin,
            credential_state=CredentialState.INVITED,
        )
        await self.guard.operation(
            AccessOperation(
                tenant_id=actor.tenant_id,
                operation_id=str(command.operation_id),
                actor_id=actor.internal_id,
                action=AccountAuditAction.CREATED,
                request_digest=request_digest(command.model_dump(mode="json")),
                resource_id=identity.uid,
            )
        )
        if await self.session.scalar(
            select(Identity.id).where(
                Identity.tenant_id == actor.tenant_id, Identity.username == command.username
            )
        ):
            raise DomainError("USERNAME_CONFLICT", "用户名已存在", 409)
        self.session.add(identity)
        await self.session.flush()
        challenge = await ChallengeService(self.session, self.settings).issue(
            identity, ChallengePurpose.ACTIVATION
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=AccountAuditAction.CREATED,
                resource_id=identity.uid,
                payload={"is_admin": identity.is_admin},
            ),
        )
        await self.session.flush()
        view = (await AccountReader(self.session).views([identity]))[0]
        await self.session.commit()
        return AccountCreated(
            account=view, activation_token=challenge.token, expires_at=challenge.expires_at
        )

    async def update(self, account_id: str, command: UpdateAccount, actor: Actor) -> AccountView:
        """CAS更新资料和可选类型；真正类型变化禁止本人操作并撤销旧认证。"""
        await self.guard.lock(actor, Permission.ACCOUNTS_MANAGE)
        identity = await self._target(account_id, actor)
        require_revision(identity.revision, command.expected_revision)
        type_changed = command.is_admin is not None and command.is_admin != identity.is_admin
        if type_changed and identity.id == actor.internal_id:
            raise DomainError("SELF_AUTHORIZATION_FORBIDDEN", "不能修改自己的账号类型", 403)
        payload: dict[str, object] = {}
        if type_changed:
            previous = identity.is_admin
            identity.is_admin = command.is_admin is True
            identity.authz_mode = AuthorizationMode.SIMPLE
            await self.guard.preserve_admin(actor.tenant_id)
            await SessionService(self.session, self.settings).revoke_all(
                identity, await database_now(self.session)
            )
            payload = {"previous_is_admin": previous, "is_admin": identity.is_admin}
        identity.display_name = command.display_name
        return await self._complete(
            identity,
            actor,
            AccountAuditAction.TYPE_CHANGED if type_changed else AccountAuditAction.UPDATED,
            payload,
        )

    async def assign(
        self, account_id: str, command: AssignAccountRoles, actor: Actor
    ) -> AccountView:
        """旧角色分配能力关闭，保留明确拒绝以防内部旧调用继续改变授权。"""
        raise DomainError(
            "ACCOUNT_ROLE_ASSIGNMENT_DISABLED", "账号已使用固定类型，不能分配角色", 410
        )

    async def set_enabled(
        self, account_id: str, command: AccountAction, actor: Actor, *, enabled: bool
    ) -> AccountView:
        """每次启停提升epoch；重新启用不会恢复旧会话或旧凭证。"""
        await self.guard.lock(actor, Permission.ACCOUNTS_MANAGE)
        identity = await self._target(account_id, actor)
        require_revision(identity.revision, command.expected_revision)
        identity.enabled = enabled
        identity.credential_epoch += 1
        await self.guard.preserve_admin(actor.tenant_id)
        return await self._complete(
            identity,
            actor,
            AccountAuditAction.ENABLED if enabled else AccountAuditAction.DISABLED,
            {"reason": command.reason},
        )

    async def reset_password(
        self, account_id: str, command: ResetAccountPassword, actor: Actor
    ) -> AccountReset:
        """为其他账号签发受限恢复凭证；管理员本人改密走当前密码和 MFA 验证。"""
        await self.guard.lock(actor, Permission.ACCOUNTS_MANAGE)
        identity = await self._target(account_id, actor)
        if identity.id == actor.internal_id:
            raise DomainError(
                "SELF_PASSWORD_RESET_FORBIDDEN", "请在个人安全页验证当前密码和 MFA 后改密", 403
            )
        await self.guard.operation(
            AccessOperation(
                tenant_id=actor.tenant_id,
                operation_id=str(command.operation_id),
                actor_id=actor.internal_id,
                action=AccountAuditAction.PASSWORD_RESET,
                request_digest=request_digest(
                    {"account_id": account_id, **command.model_dump(mode="json")}
                ),
                resource_id=identity.uid,
            )
        )
        require_revision(identity.revision, command.expected_revision)
        identity.credential_epoch += 1
        identity.credential_state = CredentialState.RESET_REQUIRED
        identity.revision += 1
        await self.guard.preserve_admin(actor.tenant_id)
        challenge = await ChallengeService(self.session, self.settings).issue(
            identity, ChallengePurpose.PASSWORD_RESET
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=AccountAuditAction.PASSWORD_RESET,
                resource_id=identity.uid,
                payload={"reason": command.reason},
            ),
        )
        await self._commit_revocation(identity)
        return AccountReset(reset_token=challenge.token, expires_at=challenge.expires_at)

    async def recover_mfa(
        self, account_id: str, command: ResetAccountPassword, actor: Actor
    ) -> AccountMfaRecovery:
        """管理员只为同租户其他人工账号签发恢复凭据，不关闭因子或交付目标会话。

        先撤销旧认证状态再签发固定五分钟的新用途挑战。目标须用本人当前密码
        消费；最后管理员遗失全部因子由部署侧受控处理，不能本人自签恢复。
        """
        await self.guard.lock(actor, Permission.ACCOUNTS_MANAGE)
        identity = await self._target(account_id, actor)
        if identity.id == actor.internal_id:
            raise DomainError("SELF_RECOVERY_FORBIDDEN", "不能为本人签发管理员MFA恢复凭据", 403)
        require_revision(identity.revision, command.expected_revision)
        return await self._issue_mfa_recovery(
            identity, command, actor, source=MfaRecoverySource.MANAGEMENT
        )

    async def recover_mfa_from_deployment(
        self, command: DeploymentMfaRecoveryCommand
    ) -> AccountMfaRecovery:
        """仅受控部署入口使用，当前管理员密码验证后签发同一种受限挑战。

        不挂HTTP路由，不绕过当前主体/管理员状态。昂贵密码计算前释放连接，
        再按租户锚点、身份的顺序锁定并复核摘要、epoch与CAS。
        """
        identity = await self.session.scalar(
            select(Identity).where(
                Identity.uid == str(command.account_id),
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
            )
        )
        identity_id, digest, epoch = (
            (identity.id, identity.password_hash, identity.credential_epoch)
            if identity is not None
            else (None, None, None)
        )
        await self.session.rollback()
        valid = await PasswordAuthenticator(self.settings).verify(command.password, digest)
        if not valid or identity_id is None:
            raise SessionService.invalid()
        policy = await self.session.scalar(
            select(TenantSecurityPolicy)
            .where(TenantSecurityPolicy.tenant_id == self.settings.bootstrap_tenant_id)
            .with_for_update()
        )
        if policy is None:
            raise DomainError("SECURITY_NOT_INITIALIZED", "请先执行受控安全初始化", 503)
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == identity_id,
                Identity.uid == str(command.account_id),
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = await database_now(self.session)
        if (
            identity is None
            or identity.kind != IdentityKind.HUMAN
            or not identity.enabled
            or identity.password_hash != digest
            or identity.credential_epoch != epoch
            or (identity.locked_until is not None and identity.locked_until > now)
        ):
            raise SessionService.invalid()
        current = await AuthorizationReader(self.session).actor(identity)
        current.require(Permission.ACCOUNTS_MANAGE)
        if not current.is_admin:
            raise DomainError("FORBIDDEN", "恢复要求当前有效人工管理员", 403)
        require_revision(identity.revision, command.expected_revision)
        return await self._issue_mfa_recovery(
            identity,
            ResetAccountPassword(
                expected_revision=command.expected_revision,
                reason=command.reason,
                operation_id=command.operation_id,
            ),
            current,
            source=MfaRecoverySource.DEPLOYMENT,
        )

    async def _issue_mfa_recovery(
        self,
        identity: Identity,
        command: ResetAccountPassword,
        actor: Actor,
        *,
        source: MfaRecoverySource,
    ) -> AccountMfaRecovery:
        """调用方已锁身份；共同签发、防重、epoch及审计不产生第二套恢复语义。"""
        factor = await self.session.scalar(
            select(MfaFactor)
            .where(
                MfaFactor.identity_id == identity.id,
                MfaFactor.tenant_id == actor.tenant_id,
                MfaFactor.enabled.is_(True),
            )
            .with_for_update()
        )
        if (
            not identity.enabled
            or identity.credential_state != CredentialState.READY
            or identity.password_hash is None
            or factor is None
        ):
            raise DomainError("MFA_RECOVERY_UNAVAILABLE", "目标账号当前不可进行MFA恢复", 409)
        await self.guard.operation(
            AccessOperation(
                tenant_id=actor.tenant_id,
                operation_id=str(command.operation_id),
                actor_id=actor.internal_id,
                action=AccountAuditAction.MFA_RECOVERY_ISSUED,
                request_digest=request_digest(
                    {
                        "account_id": identity.uid,
                        "source": source,
                        **command.model_dump(mode="json"),
                    }
                ),
                resource_id=identity.uid,
            )
        )
        sessions = SessionService(self.session, self.settings, on_revoke=self._on_revoke)
        await sessions.revoke_all(identity, await database_now(self.session))
        identity.revision += 1
        challenge = await ChallengeService(self.session, self.settings).issue(
            identity, ChallengePurpose.MFA_RECOVERY
        )
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action=AccountAuditAction.MFA_RECOVERY_ISSUED,
                resource_id=identity.uid,
                payload={"reason": command.reason, "source": source},
            ),
        )
        await sessions.commit()
        return AccountMfaRecovery(recovery_token=challenge.token, expires_at=challenge.expires_at)

    async def _target(self, account_id: str, actor: Actor) -> Identity:
        """安全锚点之后锁目标；管理入口不能把service转为可登录人工主体。"""
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.uid == parse_public_uid(account_id),
                Identity.tenant_id == actor.tenant_id,
                Identity.kind == IdentityKind.HUMAN,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if identity is None:
            raise DomainError("ACCOUNT_NOT_FOUND", "人工账号不存在", 404)
        return identity

    async def _complete(
        self, identity: Identity, actor: Actor, action: str, payload: dict[str, object]
    ) -> AccountView:
        """资料、修订及脱敏事件原子提交，提交前构建响应避免成功后读失败。"""
        identity.revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(action=action, resource_id=identity.uid, payload=payload),
        )
        await self.session.flush()
        view = (await AccountReader(self.session).views([identity]))[0]
        if action in {
            AccountAuditAction.TYPE_CHANGED,
            AccountAuditAction.ENABLED,
            AccountAuditAction.DISABLED,
        }:
            await self._commit_revocation(identity)
        else:
            await self.session.commit()
        return view

    async def _commit_revocation(self, identity: Identity) -> None:
        """账号类型、启停、密码重置均改变凭据代数，提交后仅通知目标账号。"""
        target = SessionRevocation(identity.tenant_id, identity.id, None)
        await self.session.commit()
        if self._on_revoke:
            await self._on_revoke(target)
