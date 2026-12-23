"""首位管理员的持久化边界；租户安全策略主键在多个 API 或部署进程间仲裁首次创建。"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.modules.identity.access_models import TenantSecurityPolicy
from agent_platform.modules.identity.constants import AuthorizationMode, IdentityKind
from agent_platform.modules.identity.models import Identity
from agent_platform.shared.contracts import DomainError


class InitialAdministrator:
    """复用安全策略作为永久安装标记；普通、历史或已停用的人工账号也会关闭首次入口。"""

    def __init__(self, session: AsyncSession, tenant_id: str) -> None:
        self.session = session
        self.tenant_id = tenant_id

    async def installed(self) -> bool:
        """只读核验可信租户，兼容旧部署缺少策略行的情况。"""
        if await self.session.get(TenantSecurityPolicy, self.tenant_id) is not None:
            return True
        human = (
            select(Identity.id)
            .where(Identity.tenant_id == self.tenant_id, Identity.kind == IdentityKind.HUMAN)
            .limit(1)
        )
        return await self.session.scalar(human) is not None

    @staticmethod
    def already_installed() -> DomainError:
        """网页与部署命令使用同一冲突码，指示调用方转入登录。"""
        return DomainError("SETUP_COMPLETE", "系统已初始化，请使用已有账号登录", 409)

    async def create(self, username: str, password_hash: str) -> Identity:
        """在调用方事务内预留唯一策略行并创建管理员；失败由调用方整体回滚。"""
        if await self.installed():
            raise self.already_installed()
        self.session.add(TenantSecurityPolicy(tenant_id=self.tenant_id))
        try:
            await self.session.flush()
        except IntegrityError as error:
            # 只解释安全策略主键竞争；其他存储错误不能报告初始化成功。
            if DatabaseErrors.code(error) in DatabaseErrors.DUPLICATE:
                raise self.already_installed() from error
            raise
        identity = Identity(
            tenant_id=self.tenant_id,
            username=username,
            password_hash=password_hash,
            permissions=[],
            is_admin=True,
            authz_mode=AuthorizationMode.SIMPLE,
            kind=IdentityKind.HUMAN,
        )
        self.session.add(identity)
        await self.session.flush()
        return identity
