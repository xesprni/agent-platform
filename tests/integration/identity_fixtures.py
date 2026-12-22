"""显式建立真实身份，供数字外键的集成测试复用；不伪造数据库键。"""

import base64
from dataclasses import dataclass
from datetime import UTC, datetime

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import AuthorizationMode, IdentityKind
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.modules.identity.schemas import (
    Actor,
    HumanPermissions,
    LoginCommand,
    Permission,
)
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.identity.session_contracts import (
    ConfirmEnrollmentCommand,
    LoginMetadata,
    SessionGrant,
)
from agent_platform.modules.identity.session_service import SessionService


async def enroll_test_account(
    database: Database, settings: Settings, command: LoginCommand
) -> SessionGrant:
    """为本测试新建的人工账号真实完成密码登录与首次 TOTP 绑定，返回完整会话和恢复码。"""
    async with database.sessions() as session:
        service = SessionService(session, settings)
        limited = await service.login(command)
        assert isinstance(limited, SessionGrant) and not limited.response.user.mfa_enabled
        actor = await IdentityService(session, settings).authenticate(
            limited.response.access_token, allow_enrollment=True
        )
        pending = await service.enroll(actor, command.password)
        secret, enrollment_id = pending["secret"], pending["enrollment_id"]
        assert isinstance(secret, str) and isinstance(enrollment_id, str)
        totp = OtpProvider(settings)._totp(base64.b32decode(secret))
        code = totp.generate(int(datetime.now(UTC).timestamp())).decode()
        return await service.confirm(
            actor, ConfirmEnrollmentCommand(enrollment_id=enrollment_id, code=code), LoginMetadata()
        )


@dataclass(frozen=True, kw_only=True)
class ActorFixtureOptions:
    """同一测试身份的公开字段；内部键只能由数据库生成。"""

    tenant_id: str
    username: str = "tester"
    kind: str = "human"
    is_admin: bool = False
    permissions: frozenset[str] | None = None
    password_hash: str | None = None
    uid: str | None = None


async def persisted_actor(database: Database, options: ActorFixtureOptions) -> Actor:
    """真实授权读取：人工默认普通账号；受限权限须显式选择service。

    permissions对人工仅植入历史JSON，不改变固定能力，管理场景须明确is_admin。
    """
    human = options.kind == IdentityKind.HUMAN
    permissions = options.permissions
    if permissions is None:
        permissions = frozenset() if human else HumanPermissions.STANDARD - {Permission.REVIEW}
    row = Identity(
        tenant_id=options.tenant_id,
        username=options.username,
        kind=options.kind,
        is_admin=options.is_admin if human else False,
        authz_mode=AuthorizationMode.SIMPLE if human else AuthorizationMode.LEGACY,
        permissions=sorted(permissions),
        password_hash=options.password_hash,
    )
    if options.uid is not None:
        row.uid = options.uid
    async with database.sessions.begin() as session:
        session.add(row)
        await session.flush()
        return await AuthorizationReader(session).actor(row)
