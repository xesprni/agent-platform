"""租户安全策略的类型化读取和原子更新；无策略时只读配置默认。"""

from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_guard import AccessGuard, require_revision
from agent_platform.modules.identity.access_models import TenantSecurityPolicy
from agent_platform.modules.identity.access_schemas import (
    SecurityPolicyOptions,
    SecurityPolicyView,
    UpdateSecurityPolicy,
)
from agent_platform.modules.identity.schemas import Actor, Permission


class SecurityPolicyService:
    """登录读取不隐式创建策略；更新和审计在调用用例内同事务提交。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    async def current(self, tenant_id: str) -> SecurityPolicyView:
        """返回数据库覆盖或类型化配置默认；首次读取revision为0。"""
        policy = await self.session.get(TenantSecurityPolicy, tenant_id)
        defaults = SecurityPolicyOptions(
            access_token_seconds=self.settings.access_token_seconds,
            refresh_token_seconds=self.settings.refresh_token_seconds,
            session_absolute_seconds=self.settings.session_absolute_seconds,
            reauth_seconds=self.settings.reauth_seconds,
            password_min_length=self.settings.password_min_length,
        )
        options = SecurityPolicyOptions.model_validate(
            {**defaults.model_dump(), **(policy.options if policy else {})}
        )
        return SecurityPolicyView(
            **options.model_dump(),
            revision=policy.revision if policy else 0,
            mfa_mode="local_password" if self.settings.local_dev_skip_mfa else "required",
        )

    async def update(self, command: UpdateSecurityPolicy, actor: Actor) -> SecurityPolicyView:
        """安全策略更新校验当前管理员权限和会话；缩短期限由认证链后续验证采用。"""
        guard = AccessGuard(self.session, local_dev_skip_mfa=self.settings.local_dev_skip_mfa)
        policy = await guard.lock(actor, Permission.SECURITY_MANAGE)
        require_revision(policy.revision, command.expected_revision)
        policy.options = SecurityPolicyOptions.model_validate(
            command.model_dump(exclude={"expected_revision", "reason"})
        ).model_dump()
        policy.revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="security.policy.updated",
                resource_id=actor.tenant_id,
                payload={"revision": policy.revision, "reason": command.reason},
            ),
        )
        await self.session.commit()
        return await self.current(actor.tenant_id)
