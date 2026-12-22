"""账户、角色与安全策略的具名输入/投影；可信身份不从正文获取。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_platform.modules.identity.constants import SecurityDefaults
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.identity.session_contracts import UtcDatetime


class AccessInput(BaseModel):
    """新管理协议拒绝未知字段，避免可信上下文被误作业务输入。"""

    model_config = ConfigDict(extra="forbid")


class SecurityPolicyOptions(AccessInput):
    """安全期限有硬上限；首期无空闲退出或强制MFA设置。"""

    access_token_seconds: int = Field(
        default=SecurityDefaults.ACCESS_TOKEN_SECONDS,
        ge=60,
        le=SecurityDefaults.ACCESS_TOKEN_SECONDS,
    )
    refresh_token_seconds: int = Field(
        default=SecurityDefaults.REFRESH_TOKEN_SECONDS,
        ge=300,
        le=SecurityDefaults.REFRESH_TOKEN_SECONDS,
    )
    session_absolute_seconds: int = Field(
        default=SecurityDefaults.SESSION_ABSOLUTE_SECONDS,
        ge=300,
        le=SecurityDefaults.SESSION_ABSOLUTE_SECONDS,
    )
    reauth_seconds: int = Field(
        default=SecurityDefaults.REAUTH_SECONDS, ge=30, le=SecurityDefaults.REAUTH_SECONDS
    )
    password_min_length: int = Field(
        default=SecurityDefaults.PASSWORD_MIN_LENGTH,
        ge=SecurityDefaults.PASSWORD_MIN_LENGTH,
        le=SecurityDefaults.PASSWORD_MAX_LENGTH,
    )


class SecurityPolicyView(SecurityPolicyOptions):
    """展示适用于所有人工账号的登录 MFA 模式。只有显式本机开发模式允许免验。"""

    revision: int = 0
    mfa_mode: Literal["required", "local_password"] = "required"


class UpdateSecurityPolicy(SecurityPolicyOptions):
    """CAS更新策略，必须说明原因。"""

    expected_revision: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=500)


class RoleSummary(BaseModel):
    """账号详情中可公开的角色来源。"""

    id: str
    code: str
    name: str
    enabled: bool


class AccountView(BaseModel):
    """不包含内部键、凭据或认证秘密的账号投影。"""

    id: str
    username: str
    display_name: str
    kind: str
    is_admin: bool = False
    enabled: bool
    credential_state: str
    revision: int
    roles: list[RoleSummary]
    permissions: list[str]
    mfa_enabled: bool
    created_at: datetime
    last_login_at: datetime | None


class AccountPage(BaseModel):
    """有界账号分页。"""

    items: list[AccountView]
    total: int


class CreateAccount(AccessInput):
    """管理员开通待激活人工账号；不设置共享初始密码。"""

    username: str = Field(min_length=1, max_length=120, pattern=r"^[^\s]+$")
    display_name: str = Field(min_length=1, max_length=120)
    is_admin: bool = False
    operation_id: UUID


class UpdateAccount(AccessInput):
    """更新资料及可选账号类型；类型变化须锁内验证并撤销旧认证状态。"""

    display_name: str = Field(min_length=1, max_length=120)
    expected_revision: int = Field(ge=1)
    is_admin: bool | None = None

    @model_validator(mode="after")
    def supplied_type_is_nonnull(self) -> "UpdateAccount":
        """可省略类型；显式null不是合法账号类型。"""
        if "is_admin" in self.model_fields_set and self.is_admin is None:
            raise ValueError("账号类型不能为null")
        return self


class AssignAccountRoles(AccessInput):
    """完整替换角色集合，重复角色安全归一化。"""

    role_ids: list[UUID] = Field(max_length=SecurityDefaults.MAX_ROLES)
    expected_revision: int = Field(ge=1)


class AccountAction(AccessInput):
    """启停及恢复操作必须包含当前修订与原因。"""

    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)


class ResetAccountPassword(AccountAction):
    """密码恢复只签发一次受限凭证，不返回目标JWT。"""

    operation_id: UUID


class DeploymentMfaRecoveryCommand(ResetAccountPassword):
    """仅受控主机CLI可调用；密码不进入摘要、日志或公开HTTP协议。"""

    account_id: UUID
    password: str = Field(repr=False, min_length=1, max_length=256)


class AccountCreated(BaseModel):
    """明文激活凭证仅本次返回；调用方受控交付。"""

    account: AccountView
    activation_token: str
    expires_at: UtcDatetime


class AccountReset(BaseModel):
    """明文恢复凭证仅本次返回。"""

    reset_token: str
    expires_at: UtcDatetime


class AccountMfaRecovery(BaseModel):
    """管理员只收到限定恢复凭据，目标仍须验证本人当前密码。"""

    recovery_token: str = Field(repr=False)
    expires_at: UtcDatetime


class RoleView(BaseModel):
    """角色权限、成员数与当前操作者的显式委派能力。"""

    id: str
    code: str
    name: str
    description: str
    kind: str
    enabled: bool
    permissions: list[str]
    member_count: int
    revision: int
    can_assign: bool


class RolePage(BaseModel):
    """有界角色分页。"""

    items: list[RoleView]
    total: int


class CreateRole(AccessInput):
    """自定义角色只能组合本人业务权限，不能创建管理委派边界。"""

    code: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_.-]*$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    kind: Literal["human", "service"] = "human"
    permissions: set[Permission]
    operation_id: UUID


class UpdateRole(AccessInput):
    """角色修改保留草稿冲突语义；权限与启停均在安全锁内复核。"""

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    permissions: set[Permission] | None = None

    @model_validator(mode="after")
    def changes_present(self) -> "UpdateRole":
        """拒绝无任何变更的空更新。"""
        if all(
            value is None for value in (self.name, self.description, self.enabled, self.permissions)
        ):
            raise ValueError("至少提供一个更新字段")
        return self
