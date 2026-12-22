"""可信身份与能力集合；业务参数不能伪造 actor 或 tenant。"""

from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.shared.contracts import DomainError


class Permission(StrEnum):
    """基础权限独立授权，审核不能由普通编辑权限推导。"""

    READ = "read"
    EDIT = "edit"
    REVIEW = "review"
    PUBLISH = "publish"
    EXECUTE = "execute"
    DATA_READ = "data.read"
    CONNECTION_MANAGE = "connections.manage"
    IDENTITY_MANAGE = "identity.manage"
    ACCOUNTS_READ = "accounts.read"
    ACCOUNTS_MANAGE = "accounts.manage"
    ROLES_READ = "roles.read"
    ROLES_MANAGE = "roles.manage"
    APPLICATIONS_READ = "applications.read"
    APPLICATIONS_MANAGE = "applications.manage"
    SECURITY_READ = "security.read"
    SECURITY_MANAGE = "security.manage"
    SECURITY_AUDIT_READ = "security.audit.read"


class HumanPermissions:
    """人工账号的两组固定能力；角色表和旧权限JSON均不参与当前人工授权。"""

    STANDARD: Final[frozenset[str]] = frozenset(
        {
            Permission.READ,
            Permission.EDIT,
            Permission.REVIEW,
            Permission.PUBLISH,
            Permission.EXECUTE,
            Permission.DATA_READ,
            Permission.CONNECTION_MANAGE,
        }
    )
    ADMIN_ONLY: Final[frozenset[str]] = frozenset(
        {
            Permission.IDENTITY_MANAGE,
            Permission.ACCOUNTS_READ,
            Permission.ACCOUNTS_MANAGE,
            Permission.APPLICATIONS_READ,
            Permission.APPLICATIONS_MANAGE,
            Permission.SECURITY_READ,
            Permission.SECURITY_MANAGE,
            Permission.SECURITY_AUDIT_READ,
        }
    )
    ADMIN: Final[frozenset[str]] = STANDARD | ADMIN_ONLY
    LEGACY_ADMIN_MARKERS: Final[frozenset[str]] = frozenset(
        {
            Permission.IDENTITY_MANAGE,
            Permission.ACCOUNTS_MANAGE,
            Permission.SECURITY_MANAGE,
        }
    )

    @classmethod
    def current(cls, *, is_admin: bool) -> frozenset[str]:
        """按数据库权威类型投影固定能力，不读取或修改历史角色事实。"""
        return cls.ADMIN if is_admin else cls.STANDARD


class ActorRoleSummary(BaseModel):
    """可信身份公开只读的角色来源；无内部键及管理输入。"""

    model_config = ConfigDict(frozen=True)
    id: str
    code: str
    name: str
    enabled: bool


class Actor(BaseModel):
    """从有效账号实时加载的身份；JWT 仅携带稳定标识。"""

    model_config = ConfigDict(frozen=True)
    id: str
    internal_id: int = Field(exclude=True)
    tenant_id: str
    username: str
    kind: str = "human"
    permissions: frozenset[str]
    is_admin: bool = False
    roles: tuple[ActorRoleSummary, ...] = ()

    session_id: str | None = Field(default=None, exclude=True)
    auth_time: datetime | None = Field(default=None, exclude=True)
    auth_methods: frozenset[str] = Field(default_factory=frozenset, exclude=True)
    token_expires_at: datetime | None = Field(default=None, exclude=True)
    # Workflow 子节点的资源读取是服务端固定包驱动的短时能力，不写回身份权限。
    workflow_runtime_read: bool = Field(default=False, exclude=True)

    def require(self, permission: str) -> None:
        """缺少能力时拒绝；固定 Workflow 节点可获得受控的内部读取能力。

        ``workflow_runtime_read`` 仅由可信 Workflow 执行上下文注入，不能由
        请求正文或持久化身份设置，因此不会把管理台 READ 写入应用服务身份。
        """
        if permission not in self.permissions and not (
            permission == Permission.READ and self.workflow_runtime_read
        ):
            raise DomainError("FORBIDDEN", "当前身份缺少操作权限", 403)


class LoginCommand(BaseModel):
    """登录输入；tenant 用于同名账号隔离。"""

    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=256)
    tenant_id: str = "default"


class CreateIdentityCommand(BaseModel):
    """由租户管理员创建的用户或服务身份，不接受跨租户目标。"""

    username: str = Field(min_length=1, max_length=120)
    password: str | None = Field(default=None, min_length=12, max_length=256)
    kind: str = Field(default="human", pattern="^(human|service)$")
    permissions: set[Permission]
