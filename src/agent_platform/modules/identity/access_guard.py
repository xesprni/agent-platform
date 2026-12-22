"""安全变更的共同事务边界；固定先租户锚点、后人工主体的锁顺序。"""

import hashlib
import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.access_models import (
    AccessOperation,
    TenantSecurityPolicy,
)
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import (
    CredentialState,
    IdentityKind,
    SecurityDefaults,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.identity.session_contracts import AuthLimits, SessionAccess
from agent_platform.modules.identity.session_models import AuthSession, MfaFactor
from agent_platform.shared.contracts import DomainError


class AccessGuard:
    """仅由管理用例使用；读路径不创建策略，变更必须已有受控初始化锚点。"""

    def __init__(self, session: AsyncSession, *, local_dev_skip_mfa: bool = False) -> None:
        self.session = session
        self.local_dev_skip_mfa = local_dev_skip_mfa

    async def lock(self, actor: Actor, permission: Permission) -> TenantSecurityPolicy:
        """锁内复核身份、当前权限和会话；管理员持有效完整会话即可执行管理操作。"""
        if actor.kind != IdentityKind.HUMAN:
            raise DomainError("HUMAN_REQUIRED", "此操作仅允许人工账号", 403)
        policy = await self.session.scalar(
            select(TenantSecurityPolicy)
            .where(TenantSecurityPolicy.tenant_id == actor.tenant_id)
            .with_for_update()
        )
        if policy is None:
            raise DomainError("SECURITY_NOT_INITIALIZED", "请先执行受控安全初始化", 503)
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == actor.internal_id,
                Identity.uid == actor.id,
                Identity.tenant_id == actor.tenant_id,
            )
            .execution_options(populate_existing=True)
        )
        if identity is None:
            raise DomainError("UNAUTHENTICATED", "身份已失效", 401)
        current = await AuthorizationReader(self.session).actor(identity)
        current.require(permission)
        now = await database_now(self.session)
        if identity.credential_state != CredentialState.READY or (
            identity.locked_until is not None and identity.locked_until > now
        ):
            raise DomainError("UNAUTHENTICATED", "身份认证状态已改变", 401)
        auth_time = actor.auth_time
        if actor.session_id is not None:
            # 请求可能在租户锁上等待，认证入口之后的停用/再启用也必须使旧请求失效。
            authenticated = await self.session.scalar(
                select(AuthSession)
                .where(
                    AuthSession.uid == parse_public_uid(actor.session_id),
                    AuthSession.identity_id == identity.id,
                    AuthSession.tenant_id == actor.tenant_id,
                )
                .execution_options(populate_existing=True)
            )
            if (
                authenticated is None
                or authenticated.revoked_at is not None
                or authenticated.credential_epoch != identity.credential_epoch
                or authenticated.effective_expires_at <= now
            ):
                raise DomainError("UNAUTHENTICATED", "认证会话已失效", 401)
            factor_enabled = await self.session.scalar(
                select(MfaFactor.enabled).where(
                    MfaFactor.identity_id == identity.id, MfaFactor.tenant_id == actor.tenant_id
                )
            )
            if (
                authenticated.access_level(
                    factor_enabled=bool(factor_enabled),
                    local_dev_skip_mfa=self.local_dev_skip_mfa,
                )
                != SessionAccess.FULL
            ):
                raise DomainError("UNAUTHENTICATED", "请按当前认证方式重新登录", 401)
            if current.is_admin:
                return policy
            auth_time = authenticated.auth_time
        window = min(
            AuthLimits.SENSITIVE_PROOF_SECONDS,
            policy.options.get("reauth_seconds", SecurityDefaults.REAUTH_SECONDS),
        )
        if auth_time is None or not 0 <= (aware(now) - aware(auth_time)).total_seconds() <= window:
            raise DomainError("REAUTHENTICATION_REQUIRED", "请先完成近期身份验证", 403)
        return policy

    async def delegable_ids(self, actor: Actor) -> set[int]:
        """人工委派已关闭；保留旧内部调用契约但不再读取历史角色授权。"""
        return set()

    async def preserve_admin(self, tenant_id: str) -> None:
        """租户锁内至少保留一个可认证is_admin人工账号，待激活/锁定者不计。"""
        await self.session.flush()
        now = await database_now(self.session)
        candidate = await self.session.scalar(
            select(Identity.id)
            .where(
                Identity.tenant_id == tenant_id,
                Identity.kind == IdentityKind.HUMAN,
                Identity.is_admin.is_(True),
                Identity.enabled.is_(True),
                Identity.credential_state == CredentialState.READY,
                Identity.password_hash.is_not(None),
                or_(Identity.locked_until.is_(None), Identity.locked_until <= now),
            )
            .limit(1)
        )
        if candidate is None:
            raise DomainError("LAST_ADMIN_REQUIRED", "必须保留至少一位有效人工管理员", 409)

    async def operation(self, operation: AccessOperation) -> None:
        """锚点锁保护防重；相同请求也不重新返回或生成一次性秘密。"""
        existing = await self.session.scalar(
            select(AccessOperation).where(
                AccessOperation.tenant_id == operation.tenant_id,
                AccessOperation.operation_id == operation.operation_id,
            )
        )
        if existing is not None:
            if (
                existing.action != operation.action
                or existing.request_digest != operation.request_digest
                or existing.actor_id != operation.actor_id
            ):
                raise DomainError("IDEMPOTENCY_CONFLICT", "操作标识已用于不同请求", 409)
            raise DomainError(
                "OPERATION_ALREADY_COMPLETED", "操作已完成，请读取资源核验；一次凭证不可重取", 409
            )
        self.session.add(operation)


def request_digest(value: object) -> str:
    """摘要仅接收无秘密的已校验业务投影，序列化顺序固定。"""
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
        ).encode()
    ).hexdigest()


def require_revision(actual: int, expected: int) -> None:
    """过期草稿不能覆盖已提交变更。"""
    if actual != expected:
        raise DomainError("REVISION_CONFLICT", "资源已改变，请重新读取后比较", 409)
