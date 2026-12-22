"""应用管理用例；安全锚点、专用身份、凭据元数据及审计原子提交。"""

import secrets

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import (
    Application,
    ApplicationCredential,
    ApplicationPolicyGrant,
    ApplicationRateBucket,
)
from agent_platform.modules.applications.projection import ResultProjector
from agent_platform.modules.applications.reader import ApplicationReader, credential_view
from agent_platform.modules.applications.schemas import (
    ApplicationBudgets,
    ApplicationView,
    CreateApplication,
    CredentialIssued,
    IssueCredential,
    UpdateApplication,
    UpdateBudgets,
    UpdateGrants,
)
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.access_guard import (
    AccessGuard,
    request_digest,
    require_revision,
)
from agent_platform.modules.identity.access_models import (
    AccessOperation,
)
from agent_platform.modules.identity.constants import AuthorizationMode, IdentityKind
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.identity.tokens import opaque_digest
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.shared.contracts import DomainError


class ApplicationService:
    """入口不修改ORM；所有安全写入先复核当前人工管理能力及会话有效性。"""

    def __init__(self, session: AsyncSession, *, local_dev_skip_mfa: bool = False) -> None:
        self.session = session
        self.guard = AccessGuard(session, local_dev_skip_mfa=local_dev_skip_mfa)

    async def create(self, command: CreateApplication, actor: Actor) -> ApplicationView:
        """同事务创建显式legacy最小service主体，不继承人工简化权限模式。"""
        await self.guard.lock(actor, Permission.APPLICATIONS_MANAGE)
        uid = new_id()
        await self._operation(
            str(command.operation_id),
            "security.application.created",
            uid,
            command.model_dump(mode="json"),
            actor,
        )
        owner = await self._owner(str(command.owner_id) if command.owner_id else actor.id, actor)
        identity = Identity(
            tenant_id=actor.tenant_id,
            username=f"application:{uid}",
            display_name=command.name,
            kind=IdentityKind.SERVICE,
            service_purpose="application",
            authz_mode=AuthorizationMode.LEGACY,
            permissions=[Permission.EXECUTE, Permission.DATA_READ],
            password_hash=None,
        )
        self.session.add(identity)
        await self.session.flush()
        budgets = ApplicationBudgets()
        row = Application(
            uid=uid,
            tenant_id=actor.tenant_id,
            name=command.name,
            description=command.description,
            owner_identity_id=owner.id,
            service_identity_id=identity.id,
            budgets=budgets.model_dump(),
            scopes=[],
            revision=0,
        )
        self.session.add(row)
        await self.session.flush()
        now = await database_now(self.session)
        for purpose in ("api",):
            tenant_key = f"tenant:{actor.tenant_id}:{purpose}"
            if await self.session.get(ApplicationRateBucket, tenant_key) is None:
                self.session.add(
                    ApplicationRateBucket(
                        key=tenant_key, tokens=ApplicationLimits.TENANT_BURST, updated_at=now
                    )
                )
            self.session.add(
                ApplicationRateBucket(
                    key=f"application:{row.id}:{purpose}", tokens=budgets.burst, updated_at=now
                )
            )
        return await self._complete(row, actor, "security.application.created", {})

    async def update(
        self, application_id: str, command: UpdateApplication, actor: Actor
    ) -> ApplicationView:
        """CAS资料与启停；重新启用不改变凭据自身的禁用或撤销事实。"""
        row = await self._target(application_id, actor)
        require_revision(row.revision, command.expected_revision)
        if command.name is not None:
            row.name = command.name
        if command.description is not None:
            row.description = command.description
        if command.owner_id is not None:
            row.owner_identity_id = (await self._owner(str(command.owner_id), actor)).id
        if command.enabled is not None:
            row.enabled = command.enabled
            row.authz_revision += 1
        return await self._complete(
            row, actor, "security.application.updated", {"reason": command.reason}
        )

    async def grants(
        self, application_id: str, command: UpdateGrants, actor: Actor
    ) -> ApplicationView:
        """完整替换策略集合；有限输出目录与已发布精确版本同事务核验。"""
        row = await self._target(application_id, actor)
        require_revision(row.revision, command.expected_revision)
        ids = [str(grant.policy_id) for grant in command.grants]
        published = (
            (
                await self.session.execute(
                    select(Policy, PolicyVersion)
                    .join(
                        PolicyVersion,
                        (PolicyVersion.policy_id == Policy.id)
                        & (PolicyVersion.version == Policy.active_version),
                    )
                    .where(
                        Policy.uid.in_(ids),
                        Policy.tenant_id == actor.tenant_id,
                        PolicyVersion.tenant_id == actor.tenant_id,
                        Policy.deleted_at.is_(None),
                    )
                    .order_by(Policy.id)
                    .with_for_update()
                )
            ).all()
            if ids
            else []
        )
        policies = {policy.uid: (policy, version) for policy, version in published}
        if len(policies) != len(ids):
            raise DomainError("POLICY_NOT_PUBLISHED", "所选策略尚未发布或不可用", 409)
        projector = ResultProjector()
        for grant in command.grants:
            projector.freeze(
                policies[str(grant.policy_id)][1].bundle.get("output_schema"),
                grant.allowed_output_paths,
            )
        await self.session.execute(
            delete(ApplicationPolicyGrant).where(ApplicationPolicyGrant.application_id == row.id)
        )
        self.session.add_all(
            ApplicationPolicyGrant(
                application_id=row.id,
                policy_id=policies[str(grant.policy_id)][0].id,
                can_execute=grant.can_execute,
                can_read=grant.can_read,
                allowed_output_paths=grant.allowed_output_paths,
            )
            for grant in command.grants
        )
        row.scopes = [str(scope) for scope in command.scopes]
        row.authz_revision += 1
        return await self._complete(
            row,
            actor,
            "security.application.grants_changed",
            {"policy_ids": ids, "reason": command.reason},
        )

    async def budgets(
        self, application_id: str, command: UpdateBudgets, actor: Actor
    ) -> ApplicationView:
        """预算生效不改变旧运行的固定截止及输出上限。"""
        row = await self._target(application_id, actor)
        require_revision(row.revision, command.expected_revision)
        row.budgets = command.budgets.model_dump()
        row.authz_revision += 1
        return await self._complete(
            row, actor, "security.application.budgets_changed", {"reason": command.reason}
        )

    async def issue(
        self, application_id: str, command: IssueCredential, actor: Actor
    ) -> CredentialIssued:
        """签发无到期的独立凭据，不改旧凭据；明文只在首次提交后交付。"""
        row = await self._target(application_id, actor)
        await self._operation(
            str(command.operation_id),
            "security.application.credential_issued",
            row.uid,
            {"application_id": row.uid, **command.model_dump(mode="json")},
            actor,
        )
        now = await database_now(self.session)
        previous = list(
            await self.session.scalars(
                select(ApplicationCredential)
                .where(
                    ApplicationCredential.application_id == row.id,
                    ApplicationCredential.enabled.is_(True),
                    ApplicationCredential.revoked_at.is_(None),
                    or_(
                        ApplicationCredential.expires_at.is_(None),
                        ApplicationCredential.expires_at > now,
                    ),
                )
                .order_by(ApplicationCredential.id)
                .with_for_update()
            )
        )
        if len(previous) >= ApplicationLimits.MAX_CREDENTIALS:
            raise DomainError("CREDENTIAL_LIMIT", "请先撤销一把现有凭据", 409)
        secret = ApplicationLimits.SECRET_PREFIX + secrets.token_urlsafe(48)
        hashed = opaque_digest(secret)
        key = ApiKey(identity_id=row.service_identity_id, token_hash=hashed)
        self.session.add(key)
        await self.session.flush()
        credential = ApplicationCredential(
            application_id=row.id,
            api_key_id=key.id,
            name=command.name,
            fingerprint=hashed[:12],
            created_at=now,
            expires_at=None,
            legacy_expires_at=None,
        )
        self.session.add(credential)
        row.revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="security.application.credential_issued",
                application_id=row.uid,
                resource_id=row.uid,
                payload={"fingerprint": credential.fingerprint},
            ),
        )
        await self.session.flush()
        result = CredentialIssued(
            credential=credential_view(credential),
            client_id=row.uid,
            client_secret=secret,
            expires_at=credential.expires_at,
        )
        await self.session.commit()
        return result

    async def revoke(self, application_id: str, credential_id: str, actor: Actor) -> None:
        """凭据及其ApiKey同时撤销；不取消既有接受事实。"""
        row = await self._target(application_id, actor)
        credential = await self.session.scalar(
            select(ApplicationCredential)
            .where(
                ApplicationCredential.application_id == row.id,
                ApplicationCredential.uid == parse_public_uid(credential_id),
            )
            .with_for_update()
        )
        if credential is None:
            raise DomainError("CREDENTIAL_NOT_FOUND", "凭据不存在", 404)
        credential.enabled = False
        credential.revoked_at = await database_now(self.session)
        key = await self.session.get(ApiKey, credential.api_key_id)
        if key is not None:
            key.enabled = False
        row.revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="security.application.credential_revoked",
                application_id=row.uid,
                resource_id=row.uid,
                payload={"credential_id": credential.uid},
            ),
        )
        await self.session.commit()

    async def _target(self, uid: str, actor: Actor) -> Application:
        """固定先租户安全锚点后应用锁，锁内刷新目标防止等待后覆盖。"""
        await self.guard.lock(actor, Permission.APPLICATIONS_MANAGE)
        row = await self.session.scalar(
            select(Application)
            .where(
                Application.uid == parse_public_uid(uid), Application.tenant_id == actor.tenant_id
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise DomainError("APPLICATION_NOT_FOUND", "应用不存在", 404)
        return row

    async def _owner(self, uid: str, actor: Actor) -> Identity:
        """负责人仅选本租户有效人工账号，不授予应用任何人工登录能力。"""
        row = await self.session.scalar(
            select(Identity).where(
                Identity.uid == parse_public_uid(uid),
                Identity.tenant_id == actor.tenant_id,
                Identity.kind == IdentityKind.HUMAN,
                Identity.enabled.is_(True),
            )
        )
        if row is None:
            raise DomainError("OWNER_NOT_FOUND", "负责人不存在或不可用", 404)
        return row

    async def _operation(
        self, operation_id: str, action: str, resource_id: str, payload: object, actor: Actor
    ) -> None:
        """复用安全操作回执，重复操作只能核验元数据，不能再次取秘密。"""
        await self.guard.operation(
            AccessOperation(
                tenant_id=actor.tenant_id,
                operation_id=operation_id,
                actor_id=actor.internal_id,
                action=action,
                resource_id=resource_id,
                request_digest=request_digest(payload),
            )
        )

    async def _complete(
        self, row: Application, actor: Actor, action: str, payload: dict[str, object]
    ) -> ApplicationView:
        """安全状态、修订及事件共事务；提交前完成安全响应投影。"""
        row.revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(action=action, resource_id=row.uid, payload=payload, application_id=row.uid),
        )
        await self.session.flush()
        view = (await ApplicationReader(self.session).views([row]))[0]
        await self.session.commit()
        return view
