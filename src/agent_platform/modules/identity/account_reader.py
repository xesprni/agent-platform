"""人工账户目录的有界投影；当前能力按账号类型固定，MFA状态批量读取。"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.access_schemas import AccountPage, AccountView
from agent_platform.modules.identity.constants import IdentityKind, SecurityDefaults
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, HumanPermissions, Permission
from agent_platform.modules.identity.session_models import MfaFactor
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class AccountQuery:
    """所有筛选都进入items与total同一谓词；不再提供历史角色筛选。"""

    limit: int = SecurityDefaults.PAGE_SIZE
    offset: int = 0
    search: str | None = None
    enabled: bool | None = None
    is_admin: bool | None = None
    mfa_enabled: bool | None = None


class AccountReader:
    """仅管理员可读人工账号；应用/计划等service不进入账户目录。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, account_id: str, actor: Actor) -> AccountView:
        """同租户人工详情；非法、跨租户或service统一不存在。"""
        actor.require(Permission.ACCOUNTS_READ)
        identity = await self.session.scalar(
            select(Identity).where(
                Identity.uid == parse_public_uid(account_id),
                Identity.tenant_id == actor.tenant_id,
                Identity.kind == IdentityKind.HUMAN,
            )
        )
        if identity is None:
            raise DomainError("ACCOUNT_NOT_FOUND", "账号不存在", 404)
        return (await self.views([identity]))[0]

    async def page(self, query: AccountQuery, actor: Actor) -> AccountPage:
        """稳定分页且批量读取安全摘要，计数不包含service或其他租户。"""
        actor.require(Permission.ACCOUNTS_READ)
        if (
            not 1 <= query.limit <= SecurityDefaults.MAX_PAGE_SIZE
            or not 0 <= query.offset <= SecurityDefaults.MAX_OFFSET
        ):
            raise DomainError("INVALID_PAGE", "分页参数超出范围", 422)
        conditions = [Identity.tenant_id == actor.tenant_id, Identity.kind == IdentityKind.HUMAN]
        if query.search:
            conditions.append(
                Identity.username.contains(query.search, autoescape=True)
                | Identity.display_name.contains(query.search, autoescape=True)
            )
        if query.enabled is not None:
            conditions.append(Identity.enabled == query.enabled)
        if query.is_admin is not None:
            conditions.append(Identity.is_admin == query.is_admin)
        if query.mfa_enabled is not None:
            enabled_factor = select(MfaFactor.identity_id).where(
                MfaFactor.enabled.is_(True), MfaFactor.tenant_id == actor.tenant_id
            )
            conditions.append(
                Identity.id.in_(enabled_factor)
                if query.mfa_enabled
                else Identity.id.not_in(enabled_factor)
            )
        identities = list(
            await self.session.scalars(
                select(Identity)
                .where(*conditions)
                .order_by(Identity.username, Identity.id)
                .limit(query.limit)
                .offset(query.offset)
            )
        )
        total = await self.session.scalar(
            select(func.count()).select_from(Identity).where(*conditions)
        )
        return AccountPage(items=await self.views(identities), total=total or 0)

    async def views(self, identities: list[Identity]) -> list[AccountView]:
        """只投影同租户人工；历史roles为空兼容数组，不参与当前权限计算。"""
        if not identities:
            return []
        tenant_id = identities[0].tenant_id
        if any(
            identity.kind != IdentityKind.HUMAN or identity.tenant_id != tenant_id
            for identity in identities
        ):
            raise DomainError("ACCOUNT_NOT_FOUND", "账号不存在", 404)
        factors = set(
            await self.session.scalars(
                select(MfaFactor.identity_id).where(
                    MfaFactor.identity_id.in_([identity.id for identity in identities]),
                    MfaFactor.tenant_id == tenant_id,
                    MfaFactor.enabled.is_(True),
                )
            )
        )
        return [
            AccountView(
                id=identity.uid,
                username=identity.username,
                display_name=identity.display_name,
                kind=identity.kind,
                is_admin=identity.is_admin,
                enabled=identity.enabled,
                credential_state=identity.credential_state,
                revision=identity.revision,
                roles=[],
                permissions=sorted(HumanPermissions.current(is_admin=identity.is_admin)),
                mfa_enabled=identity.id in factors,
                created_at=aware(identity.created_at),
                last_login_at=aware(identity.last_login_at) if identity.last_login_at else None,
            )
            for identity in identities
        ]
