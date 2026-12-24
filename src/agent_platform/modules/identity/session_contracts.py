"""会话协议的具名输入输出；秘密不参与对象日志表示。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from agent_platform.bootstrap.database import aware
from agent_platform.modules.identity.schemas import Actor

UtcDatetime = Annotated[datetime, AfterValidator(aware)]


@dataclass(frozen=True, slots=True)
class SessionRevocation:
    """仅从加锁的身份及会话构造。会话为空表示撤销此账号的全部会话。"""

    tenant_id: str
    operator: int
    session_id: str | None = field(repr=False)


RevocationHandler = Callable[[SessionRevocation], Awaitable[None]]


class AuthLimits:
    """协议固定约束和预算默认值；部署可调额度在Settings。"""

    TOKEN_BYTES: Final = 8192
    ACCOUNT_SETUP_SECONDS: Final = 24 * 60 * 60
    CHALLENGE_SECONDS: Final = 300
    RECOVERY_COUNT: Final = 10
    TOTP_STEP_SECONDS: Final = 30
    TOTP_DIGITS: Final = 6
    MAX_ATTEMPTS: Final = 3
    FAILURE_WINDOW_SECONDS: Final = 300
    FAILURE_LIMIT: Final = 3
    LOCK_SECONDS: Final = 900
    SENSITIVE_PROOF_SECONDS: Final = 300
    MAX_SESSIONS: Final = 20
    SEEN_INTERVAL_SECONDS: Final = 60
    MANAGEMENT_AUDIENCE: Final = "agent-platform-management"
    CONSOLE_TYPE: Final = "ap-console-at+jwt"


class AuthMethod(StrEnum):
    """会话实际完成的认证方式，不能从角色或请求正文推导。"""

    PASSWORD = "password"
    ADMIN_PASSWORD = "admin_password"  # 仅供识别升级前的历史记录，不再签发或接受。
    LOCAL_PASSWORD = "local_password"
    TOTP = "totp"
    RECOVERY_CODE = "recovery_code"


class SessionAccess(StrEnum):
    """按当前部署策略及实际因子状态评估持久会话的可用范围。"""

    FULL = "full"
    ENROLLMENT = "enrollment"
    INVALID = "invalid"


class ReauthenticationPurpose(StrEnum):
    """区分常规重验、改密与首次绑定所需的证明。解绑始终验证当前密码及原绑定因子。"""

    SENSITIVE_ACTION = "sensitive_action"
    CHANGE_PASSWORD = "change_password"
    ENROLL = "enroll"


class ChallengePurpose(StrEnum):
    """不透明挑战不可跨用途消费。"""

    ACTIVATION = "activation"
    PASSWORD_RESET = "password_reset"
    MFA_LOGIN = "mfa_login"
    MFA_RECOVERY = "mfa_recovery"


class FactorProof(BaseModel):
    """OTP和恢复码只能选一，是否必需由当前因子状态决定。"""

    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, repr=False, pattern=r"^\d{6}$")
    recovery_code: str | None = Field(default=None, repr=False, min_length=16, max_length=128)

    @model_validator(mode="after")
    def one_proof(self) -> "FactorProof":
        """拒绝歧义证明，避免分支间悄然降级。"""
        if self.code is not None and self.recovery_code is not None:
            raise ValueError("OTP和恢复码只能选择一个")
        return self


class VerifyMfaCommand(FactorProof):
    """完成已验证密码的短期挑战。"""

    challenge_token: str = Field(repr=False, min_length=32, max_length=128)


class ReauthenticateCommand(FactorProof):
    """按本人当前启用方式重新认证。"""

    password: str = Field(repr=False, min_length=1, max_length=256)


class DisableFactorCommand(ReauthenticateCommand):
    """解绑须验证当前密码，并提供原验证器动态码或一个未使用的恢复码。"""

    model_config = ConfigDict(
        json_schema_extra={
            "oneOf": [
                {"required": ["code"], "properties": {"code": {"type": "string"}}},
                {
                    "required": ["recovery_code"],
                    "properties": {"recovery_code": {"type": "string"}},
                },
            ]
        }
    )

    @model_validator(mode="after")
    def require_factor(self) -> "DisableFactorCommand":
        """缺少证明属于输入不完整，不应消耗账号的认证失败次数。"""
        if self.code is None and self.recovery_code is None:
            raise ValueError("请输入当前验证器动态码或恢复码")
        return self


class ChangePasswordCommand(FactorProof):
    """改密不隐式关闭MFA；成功撤销全部旧会话。"""

    current_password: str = Field(repr=False, min_length=1, max_length=256)
    new_password: str = Field(repr=False, min_length=15, max_length=256)


class SetPasswordCommand(BaseModel):
    """消费激活/重置专用凭据，不自动登录。"""

    token: str = Field(repr=False, min_length=32, max_length=128)
    new_password: str = Field(repr=False, min_length=15, max_length=256)


class RecoverMfaCommand(BaseModel):
    """目标以当前密码消费管理员受限恢复凭据，不直接取得业务会话。"""

    model_config = ConfigDict(extra="forbid")
    token: str = Field(repr=False, min_length=32, max_length=128)
    password: str = Field(repr=False, min_length=1, max_length=256)


class EnrollmentCommand(BaseModel):
    """受限绑定会话须提供当前密码。本机完整管理员会话可以直接开始首次绑定。"""

    password: str | None = Field(default=None, repr=False, min_length=1, max_length=256)


class ConfirmEnrollmentCommand(BaseModel):
    """只确认当前会话发起的绑定。"""

    enrollment_id: str
    code: str = Field(pattern=r"^\d{6}$")


class SessionUser(Actor):
    """登录用户摘要与当前个人安全状态，不公开内部会话数据。"""

    mfa_enabled: bool
    mfa_required: bool = True
    session_expires_at: UtcDatetime


class LoginComplete(BaseModel):
    """签发成功响应；刷新秘密通过HttpOnly Cookie单独交付。"""

    access_token: str = Field(repr=False)
    token_type: Literal["bearer"] = "bearer"
    user: SessionUser
    expires_in: int
    session_expires_at: UtcDatetime
    csrf_token: str | None = None
    recovery_codes: list[str] | None = Field(default=None, repr=False)


class MfaRequired(BaseModel):
    """密码成功仅产生限定MFA挑战，不能用于业务访问。"""

    next_step: Literal["mfa"] = "mfa"
    challenge_token: str = Field(repr=False)
    expires_at: UtcDatetime


@dataclass(frozen=True, kw_only=True)
class LoginMetadata:
    """来自协议适配层的可信来源，不能使用任意转发头。"""

    ip: str | None = None
    user_agent: str | None = None


@dataclass(frozen=True, kw_only=True)
class SessionGrant:
    """已提交的会话交付，明文刷新凭据不能进入日志。"""

    response: LoginComplete = field(repr=False)
    refresh_token: str = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class IssuedChallenge:
    """限定凭据仅在首次签发返回，由调用事务提交。"""

    token: str = field(repr=False)
    expires_at: datetime
