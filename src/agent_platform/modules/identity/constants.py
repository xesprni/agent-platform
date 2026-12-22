"""身份与安全策略的固定边界；不依赖 Settings，供配置与协议共同引用。"""

from enum import StrEnum
from typing import Final


class SecurityDefaults:
    """期限单位为秒；会话绝对截止不能被刷新或活动延长。"""

    ACCESS_TOKEN_SECONDS: Final = 3600
    REFRESH_TOKEN_SECONDS: Final = 172800
    SESSION_ABSOLUTE_SECONDS: Final = 172800
    REAUTH_SECONDS: Final = 300
    PASSWORD_MIN_LENGTH: Final = 15
    PASSWORD_MAX_LENGTH: Final = 256
    CHALLENGE_SECONDS: Final = 3600
    PAGE_SIZE: Final = 25
    MAX_PAGE_SIZE: Final = 100
    MAX_OFFSET: Final = 100000
    MAX_ROLES: Final = 32
    MAX_TENANT_ROLES: Final = 256


class ConsoleSessionError(StrEnum):
    """管理台需要区别处理的认证响应，由 OpenAPI 同步到前端。"""

    ACCESS_EXPIRED = "AUTH_TOKEN_EXPIRED"
    REAUTHENTICATION_FAILED = "REAUTHENTICATION_FAILED"


class CredentialState(StrEnum):
    """人工凭据的合法状态。"""

    READY = "READY"
    INVITED = "INVITED"
    RESET_REQUIRED = "RESET_REQUIRED"


class AuthorizationMode(StrEnum):
    """人工使用固定类型；服务角色与历史权限互斥，禁止自动合并。"""

    SIMPLE = "simple"
    LEGACY = "legacy"
    ROLES = "roles"


class IdentityKind(StrEnum):
    """主体种类决定可用的人工能力边界。"""

    HUMAN = "human"
    SERVICE = "service"


class MfaRecoverySource(StrEnum):
    """恢复签发入口可审计区分；部署入口不经公开HTTP。"""

    MANAGEMENT = "management"
    DEPLOYMENT = "deployment"


class AccountAuditAction(StrEnum):
    """账号安全操作机器码；历史码不改名，类型变化独立可读。"""

    CREATED = "security.account.created"
    UPDATED = "security.account.updated"
    TYPE_CHANGED = "security.account.type_changed"
    ENABLED = "security.account.enabled"
    DISABLED = "security.account.disabled"
    PASSWORD_RESET = "security.account.password_reset"
    MFA_RECOVERY_ISSUED = "security.account.mfa_recovery_issued"
