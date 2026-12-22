"""当前能力的唯一读取入口；权限增加不能扩大既有运行的接受快照。"""

from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.identity.access_models import IdentityRole, Role, RolePermission
from agent_platform.modules.identity.constants import AuthorizationMode, IdentityKind
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import (
    Actor,
    ActorRoleSummary,
    HumanPermissions,
    Permission,
)
from agent_platform.shared.contracts import DomainError


class AuthorizationReader:
    """人工仅使用is_admin，服务独立选择legacy/roles；不缓存正向授权。"""

    SERVICE_FORBIDDEN: Final = HumanPermissions.ADMIN_ONLY | frozenset(
        {
            Permission.REVIEW,
            Permission.ROLES_READ,
            Permission.ROLES_MANAGE,
        }
    )

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def actor(self, identity: Identity) -> Actor:
        """从已解析主体读取当前能力；停用/未知模式失败关闭，不提交事务。"""
        if not identity.enabled:
            raise DomainError("UNAUTHENTICATED", "身份已停用", 401)
        if identity.kind == IdentityKind.HUMAN:
            # 所有人工身份只取is_admin，旧JSON、角色和委派都保留但不生效。
            return Actor(
                id=identity.uid,
                internal_id=identity.id,
                tenant_id=identity.tenant_id,
                username=identity.username,
                kind=identity.kind,
                is_admin=identity.is_admin,
                permissions=HumanPermissions.current(is_admin=identity.is_admin),
            )
        if identity.kind != IdentityKind.SERVICE:
            raise DomainError("INVALID_IDENTITY_KIND", "身份类型无效", 403)
        if identity.authz_mode == AuthorizationMode.LEGACY:
            permissions = frozenset(identity.permissions)
        elif identity.authz_mode == AuthorizationMode.ROLES:
            permissions = frozenset(
                await self.session.scalars(
                    select(RolePermission.permission_code)
                    .join(Role, Role.id == RolePermission.role_id)
                    .join(IdentityRole, IdentityRole.role_id == Role.id)
                    .where(
                        IdentityRole.identity_id == identity.id,
                        IdentityRole.tenant_id == identity.tenant_id,
                        Role.tenant_id == identity.tenant_id,
                        Role.enabled.is_(True),
                        Role.kind == identity.kind,
                    )
                )
            )
        else:
            raise DomainError("INVALID_AUTHORIZATION_MODE", "身份授权配置无效", 403)
        if identity.kind == IdentityKind.SERVICE:
            # 即使历史配置存在异常，机器主体也不能间接创建人工审核能力。
            permissions -= self.SERVICE_FORBIDDEN
        role_rows = (
            (
                await self.session.execute(
                    select(Role.uid, Role.code, Role.name, Role.enabled)
                    .join(IdentityRole, IdentityRole.role_id == Role.id)
                    .where(
                        IdentityRole.identity_id == identity.id,
                        IdentityRole.tenant_id == identity.tenant_id,
                        Role.tenant_id == identity.tenant_id,
                        Role.kind == identity.kind,
                    )
                    .order_by(Role.code)
                )
            ).all()
            if identity.authz_mode == AuthorizationMode.ROLES
            else []
        )
        return Actor(
            id=identity.uid,
            internal_id=identity.id,
            tenant_id=identity.tenant_id,
            username=identity.username,
            kind=identity.kind,
            permissions=permissions,
            roles=tuple(
                ActorRoleSummary(id=uid, code=code, name=name, enabled=enabled)
                for uid, code, name, enabled in role_rows
            ),
        )
