"""显式部署初始化固定管理员；历史角色/委派保留，不创建或恢复旧授权。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.identity.access_models import (
    IdentityRole,
    Role,
    RolePermission,
    TenantSecurityPolicy,
)
from agent_platform.modules.identity.constants import (
    AuthorizationMode,
    CredentialState,
    IdentityKind,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import HumanPermissions
from agent_platform.shared.contracts import DomainError


class AccessBootstrapService:
    """只处理部署命令明确选中的账号，不批量转换其他身份。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def ensure_admin(self, identity: Identity) -> None:
        """flush而不commit；既有simple普通账号不能凭残留历史权限恢复管理员。

        首次可信legacy/roles初始化只读原唯一权威来源确认资格；转换提升epoch
        和revision。新管理员应由IdentityService显式创建is_admin/simple后调用。
        """
        if (
            identity.kind != IdentityKind.HUMAN
            or not identity.enabled
            or not identity.password_hash
            or identity.credential_state != CredentialState.READY
        ):
            raise DomainError("INVALID_BOOTSTRAP_IDENTITY", "初始化需要有效人工管理员", 409)
        if identity.authz_mode == AuthorizationMode.SIMPLE and not identity.is_admin:
            return
        if identity.authz_mode != AuthorizationMode.SIMPLE:
            if not await self._legacy_qualified(identity):
                raise DomainError("INVALID_BOOTSTRAP_IDENTITY", "现有身份不具备管理员转换资格", 403)
            identity.is_admin = True
            identity.authz_mode = AuthorizationMode.SIMPLE
            identity.credential_epoch += 1
            identity.revision += 1
        policy = await self.session.get(TenantSecurityPolicy, identity.tenant_id)
        if policy is None:
            self.session.add(TenantSecurityPolicy(tenant_id=identity.tenant_id))
            await self.session.flush()
        await self.session.scalar(
            select(TenantSecurityPolicy)
            .where(TenantSecurityPolicy.tenant_id == identity.tenant_id)
            .with_for_update()
        )
        await self.session.flush()

    async def _legacy_qualified(self, identity: Identity) -> bool:
        """只读部署选定账号的旧权威来源；角色已撤销时不能回退旧JSON扩权。"""
        if identity.authz_mode == AuthorizationMode.LEGACY:
            return bool(HumanPermissions.LEGACY_ADMIN_MARKERS.intersection(identity.permissions))
        if identity.authz_mode != AuthorizationMode.ROLES:
            return False
        permission = await self.session.scalar(
            select(RolePermission.permission_code)
            .join(Role, Role.id == RolePermission.role_id)
            .join(IdentityRole, IdentityRole.role_id == Role.id)
            .where(
                IdentityRole.identity_id == identity.id,
                IdentityRole.tenant_id == identity.tenant_id,
                Role.tenant_id == identity.tenant_id,
                Role.kind == IdentityKind.HUMAN,
                Role.enabled.is_(True),
                RolePermission.permission_code.in_(HumanPermissions.LEGACY_ADMIN_MARKERS),
            )
            .limit(1)
        )
        return permission is not None
