"""角色目录与管理；业务能力、显式委派和受保护管理模板分别校验。"""

from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_guard import (
    AccessGuard,
    request_digest,
    require_revision,
)
from agent_platform.modules.identity.access_models import (
    AccessOperation,
    IdentityRole,
    Role,
    RoleDelegation,
    RolePermission,
)
from agent_platform.modules.identity.access_schemas import (
    CreateRole,
    RolePage,
    RoleView,
    UpdateRole,
)
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import SecurityDefaults
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class RoleQuery:
    """角色分页参数；过滤和计数使用相同谓词。"""

    limit: int = SecurityDefaults.PAGE_SIZE
    offset: int = 0
    search: str | None = None
    enabled: bool | None = None


class RoleService:
    """角色写入和审计同事务；普通编辑不提供修改委派关系的入口。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.guard = AccessGuard(session)

    async def page(self, query: RoleQuery, actor: Actor) -> RolePage:
        """批量统计权限/成员，最多读取一页角色。"""
        actor.require(Permission.ROLES_READ)
        if (
            not 1 <= query.limit <= SecurityDefaults.MAX_PAGE_SIZE
            or not 0 <= query.offset <= SecurityDefaults.MAX_OFFSET
        ):
            raise DomainError("INVALID_PAGE", "分页参数超出范围", 422)
        conditions = [Role.tenant_id == actor.tenant_id]
        if query.search:
            conditions.append(
                Role.name.contains(query.search, autoescape=True)
                | Role.code.contains(query.search, autoescape=True)
            )
        if query.enabled is not None:
            conditions.append(Role.enabled == query.enabled)
        roles = list(
            await self.session.scalars(
                select(Role)
                .where(*conditions)
                .order_by(Role.code, Role.id)
                .offset(query.offset)
                .limit(query.limit)
            )
        )
        total = await self.session.scalar(select(func.count()).select_from(Role).where(*conditions))
        return RolePage(items=await self._views(roles, actor), total=total or 0)

    async def get(self, role_id: str, actor: Actor) -> RoleView:
        """同租户详情；不存在或跨租户返回相同错误。"""
        actor.require(Permission.ROLES_READ)
        return (await self._views([await self._target(role_id, actor)], actor))[0]

    async def create(self, command: CreateRole, actor: Actor) -> RoleView:
        """自定义角色不产生委派权，权限不得超过操作者当前业务能力。"""
        await self.guard.lock(actor, Permission.ROLES_MANAGE)
        grantor_id, ceiling = await self._creation_boundary(command, actor)
        role = Role(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            code=command.code,
            name=command.name,
            description=command.description,
            kind=command.kind,
            permission_ceiling=sorted(ceiling),
        )
        await self.guard.operation(
            AccessOperation(
                tenant_id=actor.tenant_id,
                operation_id=str(command.operation_id),
                actor_id=actor.internal_id,
                action="security.role.created",
                request_digest=request_digest(
                    {**command.model_dump(mode="json"), "permissions": sorted(command.permissions)}
                ),
                resource_id=role.uid,
            )
        )
        count = await self.session.scalar(
            select(func.count()).select_from(Role).where(Role.tenant_id == actor.tenant_id)
        )
        if count and count >= SecurityDefaults.MAX_TENANT_ROLES:
            raise DomainError("ROLE_LIMIT_REACHED", "租户角色数量达到上限", 409)
        if await self.session.scalar(
            select(Role.id).where(Role.tenant_id == actor.tenant_id, Role.code == command.code)
        ):
            raise DomainError("ROLE_CODE_CONFLICT", "角色代码已存在", 409)
        self.session.add(role)
        await self.session.flush()
        self.session.add_all(
            RolePermission(role_id=role.id, permission_code=value) for value in command.permissions
        )
        self.session.add(RoleDelegation(grantor_role_id=grantor_id, target_role_id=role.id))
        return await self._complete(role, actor, "security.role.created")

    async def update(self, role_id: str, command: UpdateRole, actor: Actor) -> RoleView:
        """禁止改本人角色能力或管理模板；停用同样保护最后管理员。"""
        await self.guard.lock(actor, Permission.ROLES_MANAGE)
        role = await self._target(role_id, actor, lock=True)
        require_revision(role.revision, command.expected_revision)
        membership = await self.session.scalar(
            select(IdentityRole.id).where(
                IdentityRole.identity_id == actor.internal_id, IdentityRole.role_id == role.id
            )
        )
        if membership is not None:
            raise DomainError("SELF_AUTHORIZATION_FORBIDDEN", "不能修改本人已绑定角色", 403)
        if role.id not in await self.guard.delegable_ids(actor):
            raise DomainError("ROLE_DELEGATION_FORBIDDEN", "角色超出可管理委派范围", 403)
        if role.protected and command.permissions is not None:
            raise DomainError("PROTECTED_ROLE", "预置管理模板权限只能由受控初始化维护", 403)
        if command.permissions is not None:
            await self._validate_permissions(command.permissions, role.kind, actor)
            if not command.permissions.issubset(role.permission_ceiling):
                raise DomainError("ROLE_CEILING_EXCEEDED", "角色权限超过创建时固定上限", 403)
            await self.session.execute(
                delete(RolePermission).where(RolePermission.role_id == role.id)
            )
            self.session.add_all(
                RolePermission(role_id=role.id, permission_code=value)
                for value in command.permissions
            )
        if command.name is not None:
            role.name = command.name
        if command.description is not None:
            role.description = command.description
        if command.enabled is not None:
            role.enabled = command.enabled
        role.revision += 1
        await self.guard.preserve_admin(actor.tenant_id)
        return await self._complete(role, actor, "security.role.updated")

    async def _target(self, role_id: str, actor: Actor, *, lock: bool = False) -> Role:
        """公开UUID只比较uid；写用例先取得安全锁。"""
        statement = select(Role).where(
            Role.uid == parse_public_uid(role_id), Role.tenant_id == actor.tenant_id
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        role = await self.session.scalar(statement)
        if role is None:
            raise DomainError("ROLE_NOT_FOUND", "角色不存在", 404)
        return role

    async def _creation_boundary(self, command: CreateRole, actor: Actor) -> tuple[int, set[str]]:
        """派生目标只能组合某个已有显式委派边界内且本人当前持有的业务能力。"""
        await self._validate_permissions(command.permissions, command.kind, actor)
        grantor = Role.__table__.alias("grantor")
        rows = (
            await self.session.execute(
                select(RoleDelegation.grantor_role_id, RolePermission.permission_code)
                .join(grantor, grantor.c.id == RoleDelegation.grantor_role_id)
                .join(IdentityRole, IdentityRole.role_id == grantor.c.id)
                .join(Role, Role.id == RoleDelegation.target_role_id)
                .join(RolePermission, RolePermission.role_id == Role.id)
                .where(
                    IdentityRole.identity_id == actor.internal_id,
                    IdentityRole.tenant_id == actor.tenant_id,
                    grantor.c.tenant_id == actor.tenant_id,
                    grantor.c.enabled.is_(True),
                    grantor.c.kind == "human",
                    Role.tenant_id == actor.tenant_id,
                    Role.enabled.is_(True),
                )
            )
        ).all()
        boundaries: dict[int, set[str]] = {}
        for grantor_id, code in rows:
            boundaries.setdefault(grantor_id, set()).add(code)
        identity = await self.session.get(Identity, actor.internal_id)
        if identity is None:
            raise DomainError("UNAUTHENTICATED", "身份已失效", 401)
        if identity.authz_mode != "roles":
            raise DomainError("ROLE_DELEGATION_FORBIDDEN", "旧身份需经显式角色迁移后才能委派", 403)
        current = await AuthorizationReader(self.session).actor(identity)
        for grantor_id, boundary in sorted(boundaries.items()):
            ceiling = boundary & current.permissions
            ceiling -= {
                value
                for value in ceiling
                if value.startswith(("accounts.", "roles.", "applications.", "security."))
                or value == Permission.IDENTITY_MANAGE
            }
            if command.kind == "service":
                ceiling -= AuthorizationReader.SERVICE_FORBIDDEN
            if command.permissions.issubset(ceiling):
                return grantor_id, ceiling
        raise DomainError("ROLE_DELEGATION_FORBIDDEN", "新角色超出已有显式委派能力上限", 403)

    async def _validate_permissions(
        self, permissions: set[Permission], kind: str, actor: Actor
    ) -> None:
        """自定义组合仅业务能力；管理权限与委派边界由受控部署维护。"""
        identity = await self.session.get(Identity, actor.internal_id)
        if identity is None:
            raise DomainError("UNAUTHENTICATED", "身份已失效", 401)
        current = await AuthorizationReader(self.session).actor(identity)
        management = {
            permission
            for permission in Permission
            if permission.value.startswith(("accounts.", "roles.", "applications.", "security."))
        } | {Permission.IDENTITY_MANAGE}
        if not permissions.issubset(current.permissions) or permissions & management:
            raise DomainError("ROLE_PERMISSION_FORBIDDEN", "角色权限超出可管理业务能力", 403)
        if kind == "service" and permissions & AuthorizationReader.SERVICE_FORBIDDEN:
            raise DomainError("HUMAN_REVIEW_REQUIRED", "服务角色不能持有人工能力", 403)

    async def _views(self, roles: list[Role], actor: Actor) -> list[RoleView]:
        """成员计数、角色权限和委派集合均批量查询。"""
        if not roles:
            return []
        role_ids = [role.id for role in roles]
        permissions: dict[int, list[str]] = {role_id: [] for role_id in role_ids}
        for role_id, code in (
            await self.session.execute(
                select(RolePermission.role_id, RolePermission.permission_code)
                .where(RolePermission.role_id.in_(role_ids))
                .order_by(RolePermission.permission_code)
            )
        ).all():
            permissions[role_id].append(code)
        counts: dict[int, int] = {
            role_id: count
            for role_id, count in (
                await self.session.execute(
                    select(IdentityRole.role_id, func.count())
                    .where(
                        IdentityRole.role_id.in_(role_ids),
                        IdentityRole.tenant_id == actor.tenant_id,
                    )
                    .group_by(IdentityRole.role_id)
                )
            ).all()
        }
        allowed = await self.guard.delegable_ids(actor)
        return [
            RoleView(
                id=role.uid,
                code=role.code,
                name=role.name,
                description=role.description,
                kind=role.kind,
                enabled=role.enabled,
                permissions=permissions[role.id],
                member_count=counts.get(role.id, 0),
                revision=role.revision,
                can_assign=role.enabled and role.id in allowed,
            )
            for role in roles
        ]

    async def _complete(self, role: Role, actor: Actor, action: str) -> RoleView:
        """提交前构造投影，避免成功响应额外依赖提交后读取。"""
        record_audit(
            self.session,
            actor,
            AuditEvent(action=action, resource_id=role.uid, payload={"revision": role.revision}),
        )
        await self.session.flush()
        view = (await self._views([role], actor))[0]
        await self.session.commit()
        return view
