"""人工安全HTTP响应，公开字段与内部会话标识分离。"""

from typing import Literal

from pydantic import BaseModel, Field

from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.session_contracts import UtcDatetime


class MeView(Actor):
    """当前固定账号类型、能力和本人安全摘要。"""

    mfa_enabled: bool = False
    mfa_required: bool = True
    session_expires_at: UtcDatetime | None = None


class Completed(BaseModel):
    """单次操作已提交；响应丢失需重新核验。"""

    completed: Literal[True] = True


class CsrfView(BaseModel):
    """仅发送到可信同源的CSRF令牌。"""

    csrf_token: str
    has_refresh_cookie: bool


class Reauthenticated(BaseModel):
    """近期验证时间由服务端记录，客户端不可自行提升。"""

    authenticated_at: UtcDatetime
    auth_methods: list[str]


class EnrollmentView(BaseModel):
    """秘密只在创建待绑定请求时显示，不允许后续读取。"""

    enrollment_id: str
    secret: str = Field(repr=False)
    otpauth_uri: str
    expires_at: UtcDatetime


class SessionView(BaseModel):
    """本人会话元数据，绝不含令牌或摘要。"""

    id: str
    created_at: UtcDatetime
    last_seen_at: UtcDatetime
    expires_at: UtcDatetime
    is_current: bool
    user_agent: str | None
    ip: str | None
    revoked_at: UtcDatetime | None


class SessionPage(BaseModel):
    """有界会话分页。"""

    items: list[SessionView]
    total: int
