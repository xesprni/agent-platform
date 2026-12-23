"""长期opaque应用凭据认证；摘要复用ApiKey，不创建人工或管理身份。"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import Application, ApplicationCredential
from agent_platform.modules.applications.schemas import (
    ApplicationAccessContext,
    ApplicationBudgets,
    ApplicationCredentialProof,
)
from agent_platform.modules.audit.security import SecurityEventCommand, record_security_event
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.constants import IdentityKind
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import request_trace_id


class ApplicationAccessService:
    """新请求按实际摘要与当前状态认证；Worker不把普通凭据禁用解释为运行取消。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session, self.settings = session, settings

    @staticmethod
    def invalid() -> DomainError:
        """未知应用、秘密错误、禁用与到期统一认证失败，避免枚举。"""
        return DomainError("UNAUTHENTICATED", "应用凭据无效或已禁用", 401)

    async def authenticate(self, token: str, *, lock: bool = False) -> ApplicationAccessContext:
        """独立认证会话接受opaque凭据；普通读取提交有界最近使用及脱敏事件。

        非锁定调用不得混入其他未提交业务写入；接受事务复核请使用current(proof)。
        人工/旧应用JWT及内部bzk密钥不能进入本链路。
        """
        try:
            if not token.startswith(ApplicationLimits.SECRET_PREFIX) or not 32 <= len(token) <= 128:
                raise self.invalid()
            digest = opaque_digest(token)
            candidate = (
                await self.session.execute(
                    select(Application.uid, ApplicationCredential.uid)
                    .join(
                        ApplicationCredential,
                        ApplicationCredential.application_id == Application.id,
                    )
                    .join(ApiKey, ApiKey.id == ApplicationCredential.api_key_id)
                    .where(
                        ApiKey.token_hash == digest,
                        ApiKey.identity_id == Application.service_identity_id,
                        Application.tenant_id == self.settings.bootstrap_tenant_id,
                    )
                )
            ).one_or_none()
            if candidate is None:
                raise self.invalid()
            access = await self.current(
                ApplicationCredentialProof(
                    application_uid=candidate[0], credential_uid=candidate[1], token_hash=digest
                ),
                lock=lock, record_use=not lock,
            )
        except DomainError:
            if not lock:
                await self.session.rollback()
                record_security_event(
                    self.session,
                    SecurityEventCommand(
                        tenant_id=self.settings.bootstrap_tenant_id,
                        action="security.application.credential_rejected",
                        resource_id="openapi",
                        outcome="rejected",
                        error_code="UNAUTHENTICATED",
                        trace_id=request_trace_id.get(),
                    ),
                )
                await self.session.commit()
            raise
        return access

    async def _record_use(self, access: ApplicationAccessContext) -> None:
        """应用→凭据锁内每分钟至多一次使用事件；不记录明文或摘要。"""
        application = await self.session.scalar(
            select(Application)
            .where(Application.id == access.application_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        credential = await self.session.scalar(
            select(ApplicationCredential)
            .where(
                ApplicationCredential.id == access.credential_id,
                ApplicationCredential.application_id == access.application_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if application is None or credential is None:
            raise self.invalid()
        now = await database_now(self.session)
        cutoff = now - timedelta(seconds=ApplicationLimits.RATE_PERIOD_SECONDS)
        if application.last_used_at is None or application.last_used_at <= cutoff:
            application.last_used_at = now
        if credential.last_used_at is None or credential.last_used_at <= cutoff:
            credential.last_used_at = now
            record_audit(
                self.session,
                access.actor,
                AuditEvent(
                    action="security.application.credential_used",
                    resource_id=credential.uid,
                    application_id=application.uid,
                    payload={"credential_id": credential.uid},
                ),
            )
        await self.session.commit()

    async def current(
        self, proof: ApplicationCredentialProof, *, lock: bool = False, record_use: bool = False
    ) -> ApplicationAccessContext:
        """统一约束可信部署租户与摘要绑定；锁顺序应用、凭据、ApiKey，锁后刷新状态。"""
        application_query = select(Application).where(
            Application.uid == parse_public_uid(proof.application_uid),
            Application.tenant_id == self.settings.bootstrap_tenant_id,
        )
        if lock:
            application_query = application_query.with_for_update()
        application = await self.session.scalar(
            application_query.execution_options(populate_existing=True)
        )
        if application is None or not application.enabled:
            raise self.invalid()
        credential_query = select(ApplicationCredential).where(
            ApplicationCredential.uid == parse_public_uid(proof.credential_uid),
            ApplicationCredential.application_id == application.id,
        )
        if lock:
            credential_query = credential_query.with_for_update()
        credential = await self.session.scalar(
            credential_query.execution_options(populate_existing=True)
        )
        if credential is None:
            raise self.invalid()
        key_query = select(ApiKey).where(
            ApiKey.id == credential.api_key_id,
            ApiKey.identity_id == application.service_identity_id,
            ApiKey.token_hash == proof.token_hash,
        )
        if lock:
            key_query = key_query.with_for_update()
        key = await self.session.scalar(key_query.execution_options(populate_existing=True))
        now = await database_now(self.session)
        if (
            key is None
            or not key.enabled
            or not credential.enabled
            or credential.revoked_at is not None
            or (credential.expires_at is not None and credential.expires_at <= now)
        ):
            raise self.invalid()
        identity = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == application.service_identity_id,
                Identity.tenant_id == application.tenant_id,
                Identity.kind == IdentityKind.SERVICE,
                Identity.service_purpose == "application",
                Identity.enabled.is_(True),
            )
            .execution_options(populate_existing=True)
        )
        if identity is None:
            raise self.invalid()
        actor = await AuthorizationReader(self.session).actor(identity)
        access = ApplicationAccessContext(
            proof=proof,
            actor=actor,
            application_id=application.id,
            credential_id=credential.id,
            budgets=ApplicationBudgets(),
            legacy_scopes=frozenset(application.scopes),
        )
        cutoff = now - timedelta(seconds=ApplicationLimits.RATE_PERIOD_SECONDS)
        if record_use and not lock and any(
            used is None or used <= cutoff
            for used in (application.last_used_at, credential.last_used_at)
        ):
            # 多副本可能同时越过阈值，锁内仍刷新并复查，避免重复审计。
            await self._record_use(access)
        return access
