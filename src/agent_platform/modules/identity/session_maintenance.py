"""有界回收失效认证元数据；审计及身份事实不在此删除。"""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import database_now
from agent_platform.modules.identity.session_models import (
    AuthSession,
    IdentityChallenge,
    MfaEnrollment,
    RefreshCredential,
)


@dataclass(frozen=True, kw_only=True)
class SessionRetentionQuery:
    """保留窗口由部署者显式选择；每次最多100项，禁止无界扫描。"""

    tenant_id: str
    retention_seconds: int
    limit: int = 100

    def __post_init__(self) -> None:
        """期限必须为正且至少保留失效后一小时的重放调查窗口。"""
        if self.retention_seconds < 3600 or not 1 <= self.limit <= 100:
            raise ValueError("保留窗口至少3600秒，每批1到100项")


class SessionMaintenanceService:
    """受控维护命令可调用；不在认证请求内批量删除历史。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def purge(self, query: SessionRetentionQuery) -> int:
        """只回收指定租户、超过固定失效和保留窗口的数据，调用方提交事务。"""
        cutoff = await database_now(self.session) - timedelta(seconds=query.retention_seconds)
        sessions = (
            await self.session.scalars(
                select(AuthSession.id)
                .where(AuthSession.tenant_id == query.tenant_id, AuthSession.expires_at < cutoff)
                .order_by(AuthSession.id)
                .limit(query.limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if sessions:
            await self.session.execute(
                delete(MfaEnrollment).where(
                    MfaEnrollment.session_id.in_(sessions),
                    MfaEnrollment.tenant_id == query.tenant_id,
                )
            )
            await self.session.execute(
                delete(RefreshCredential).where(RefreshCredential.session_id.in_(sessions))
            )
            await self.session.execute(
                delete(AuthSession).where(
                    AuthSession.id.in_(sessions), AuthSession.tenant_id == query.tenant_id
                )
            )
        for model in (IdentityChallenge, MfaEnrollment):
            keys = (
                await self.session.scalars(
                    select(model.id)
                    .where(model.tenant_id == query.tenant_id, model.expires_at < cutoff)
                    .order_by(model.id)
                    .limit(query.limit)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            if keys:
                await self.session.execute(
                    delete(model).where(model.id.in_(keys), model.tenant_id == query.tenant_id)
                )
        return len(sessions)
