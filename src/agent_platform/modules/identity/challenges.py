"""限定用途挑战签发；只flush，由账户或认证用例原子提交。"""

import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.session_contracts import (
    AuthLimits,
    ChallengePurpose,
    IssuedChallenge,
)
from agent_platform.modules.identity.session_models import IdentityChallenge
from agent_platform.modules.identity.tokens import opaque_digest


class ChallengeService:
    """旧同用途挑战先作废，不可跨用途或跨凭据版本消费。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session, self.settings = session, settings

    async def issue(self, identity: Identity, purpose: ChallengePurpose) -> IssuedChallenge:
        """调用方先锁身份。按数据库时间签发，激活和密码重置有效 24 小时，MFA 有效 5 分钟。"""
        now = await database_now(self.session)
        old = (
            await self.session.scalars(
                select(IdentityChallenge)
                .where(
                    IdentityChallenge.identity_id == identity.id,
                    IdentityChallenge.purpose == purpose,
                    IdentityChallenge.consumed_at.is_(None),
                )
                .with_for_update()
            )
        ).all()
        for challenge in old:
            challenge.consumed_at = now
        token = secrets.token_urlsafe(32)
        lifetime_seconds = (
            AuthLimits.ACCOUNT_SETUP_SECONDS
            if purpose in (ChallengePurpose.ACTIVATION, ChallengePurpose.PASSWORD_RESET)
            else AuthLimits.CHALLENGE_SECONDS
        )
        expires = now + timedelta(seconds=lifetime_seconds)
        self.session.add(
            IdentityChallenge(
                tenant_id=identity.tenant_id,
                identity_id=identity.id,
                purpose=purpose,
                token_hash=opaque_digest(token),
                credential_epoch=identity.credential_epoch,
                expires_at=expires,
            )
        )
        await self.session.flush()
        return IssuedChallenge(token=token, expires_at=expires)
