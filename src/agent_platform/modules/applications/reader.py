"""应用管理读取与批量投影；不把ORM内部键或摘要放进响应。"""

from collections.abc import Sequence

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.modules.applications.models import (
    Application,
    ApplicationCredential,
    ApplicationPolicyGrant,
)
from agent_platform.modules.applications.projection import ResultProjector
from agent_platform.modules.applications.schemas import (
    ApplicationBudgets,
    ApplicationPage,
    ApplicationView,
    CredentialPage,
    CredentialView,
    GrantView,
    PolicyOption,
    PolicyOptionPage,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.shared.contracts import DomainError


def credential_view(row: ApplicationCredential) -> CredentialView:
    """仅投影可公开元数据，不反查或暴露ApiKey。"""
    return CredentialView(
        id=row.uid,
        name=row.name,
        fingerprint=row.fingerprint,
        enabled=row.enabled,
        created_at=row.created_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
    )


class ApplicationReader:
    """单页关联批量读取，查询数量不随应用条数增长。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def page(self, actor: Actor, *, limit: int = 25, offset: int = 0) -> ApplicationPage:
        """管理读取需要独立applications.read，不能由普通read推导。"""
        actor.require(Permission.APPLICATIONS_READ)
        rows = list(
            await self.session.scalars(
                select(Application)
                .where(Application.tenant_id == actor.tenant_id)
                .order_by(Application.created_at.desc(), Application.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        total = await self.session.scalar(
            select(func.count())
            .select_from(Application)
            .where(Application.tenant_id == actor.tenant_id)
        )
        return ApplicationPage(
            items=await self.views(rows, include_credentials=False), total=total or 0
        )

    async def get(self, application_id: str, actor: Actor) -> ApplicationView:
        """跨租户与非法公开标识均不泄露资源存在性。"""
        actor.require(Permission.APPLICATIONS_READ)
        row = await self.session.scalar(
            select(Application).where(
                Application.uid == parse_public_uid(application_id),
                Application.tenant_id == actor.tenant_id,
            )
        )
        if row is None:
            raise DomainError("APPLICATION_NOT_FOUND", "应用不存在", 404)
        return (await self.views([row]))[0]

    async def views(
        self, rows: Sequence[Application], *, include_credentials: bool = True
    ) -> list[ApplicationView]:
        """只由已授权读取或锁内管理服务调用；所有父资源一次批量解析。"""
        if not rows:
            return []
        ids = [row.id for row in rows]
        identity_ids = {row.owner_identity_id for row in rows} | {
            row.service_identity_id for row in rows
        }
        identities = {
            row.id: row
            for row in await self.session.scalars(
                select(Identity).where(Identity.id.in_(identity_ids))
            )
        }
        grants: dict[int, list[GrantView]] = {key: [] for key in ids}
        for grant, uid, name in (
            await self.session.execute(
                select(ApplicationPolicyGrant, Policy.uid, Policy.name)
                .join(Policy, Policy.id == ApplicationPolicyGrant.policy_id)
                .where(ApplicationPolicyGrant.application_id.in_(ids))
                .order_by(Policy.name, Policy.id)
            )
        ).all():
            grants[grant.application_id].append(
                GrantView(
                    policy_id=uid,
                    policy_name=name,
                    can_execute=grant.can_execute,
                    can_read=grant.can_read,
                    allowed_output_paths=grant.allowed_output_paths,
                )
            )
        credentials: dict[int, list[CredentialView]] = {key: [] for key in ids}
        totals = {
            application_id: count
            for application_id, count in (
                (
                    await self.session.execute(
                        select(ApplicationCredential.application_id, func.count())
                        .where(ApplicationCredential.application_id.in_(ids))
                        .group_by(ApplicationCredential.application_id)
                    )
                ).all()
            )
        }
        now = await database_now(self.session)
        active_credential = and_(
            ApplicationCredential.enabled.is_(True),
            ApplicationCredential.revoked_at.is_(None),
            or_(ApplicationCredential.expires_at.is_(None), ApplicationCredential.expires_at > now),
        )
        ranked = (
            select(
                ApplicationCredential.id,
                func.row_number()
                .over(
                    partition_by=ApplicationCredential.application_id,
                    order_by=(
                        case((active_credential, 0), else_=1),
                        ApplicationCredential.id.desc(),
                    ),
                )
                .label("position"),
            )
            .where(ApplicationCredential.application_id.in_(ids))
            .subquery()
        )
        if include_credentials:
            for credential in await self.session.scalars(
                select(ApplicationCredential)
                .join(ranked, ranked.c.id == ApplicationCredential.id)
                .where(ranked.c.position <= ApplicationLimits.CREDENTIAL_VIEW_LIMIT)
                .order_by(ranked.c.position)
            ):
                credentials[credential.application_id].append(credential_view(credential))
        return [
            ApplicationView(
                id=row.uid,
                name=row.name,
                description=row.description,
                owner_id=identities[row.owner_identity_id].uid,
                owner_name=identities[row.owner_identity_id].display_name
                or identities[row.owner_identity_id].username,
                enabled=row.enabled,
                service_identity_id=identities[row.service_identity_id].uid,
                revision=row.revision,
                authz_revision=row.authz_revision,
                scopes=row.scopes,
                grants=grants[row.id],
                budgets=ApplicationBudgets.model_validate(row.budgets),
                credentials=credentials[row.id],
                credential_total=totals.get(row.id, 0),
                created_at=row.created_at,
                last_used_at=row.last_used_at,
            )
            for row in rows
        ]

    async def credentials(
        self, application_id: str, actor: Actor, *, limit: int, offset: int
    ) -> CredentialPage:
        """完整历史有界分页，当前有效凭据优先，租户条件来自可信Actor。"""
        actor.require(Permission.APPLICATIONS_READ)
        application = await self.session.scalar(
            select(Application).where(
                Application.uid == parse_public_uid(application_id),
                Application.tenant_id == actor.tenant_id,
            )
        )
        if application is None:
            raise DomainError("APPLICATION_NOT_FOUND", "应用不存在", 404)
        now = await database_now(self.session)
        active = and_(
            ApplicationCredential.enabled.is_(True),
            ApplicationCredential.revoked_at.is_(None),
            or_(ApplicationCredential.expires_at.is_(None), ApplicationCredential.expires_at > now),
        )
        rows = await self.session.scalars(
            select(ApplicationCredential)
            .where(ApplicationCredential.application_id == application.id)
            .order_by(
                case((active, 0), else_=1),
                ApplicationCredential.created_at.desc(),
                ApplicationCredential.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        total = await self.session.scalar(
            select(func.count())
            .select_from(ApplicationCredential)
            .where(ApplicationCredential.application_id == application.id)
        )
        return CredentialPage(items=[credential_view(row) for row in rows], total=total or 0)

    async def policy_options(self, actor: Actor, *, limit: int, offset: int) -> PolicyOptionPage:
        """目录仅给应用管理者，固定active_version联表，不加载其他版本或全bundle。"""
        actor.require(Permission.APPLICATIONS_MANAGE)
        conditions = [
            Policy.tenant_id == actor.tenant_id,
            Policy.deleted_at.is_(None),
            Policy.active_version.is_not(None),
            PolicyVersion.tenant_id == actor.tenant_id,
        ]
        query = (
            select(
                Policy.uid,
                Policy.name,
                PolicyVersion.version,
                PolicyVersion.bundle["output_schema"],
            )
            .join(
                PolicyVersion,
                (PolicyVersion.policy_id == Policy.id)
                & (PolicyVersion.version == Policy.active_version),
            )
            .where(*conditions)
        )
        rows = (
            await self.session.execute(
                query.order_by(Policy.name, Policy.id).limit(limit).offset(offset)
            )
        ).all()
        total = await self.session.scalar(select(func.count()).select_from(query.subquery()))
        projector = ResultProjector()
        return PolicyOptionPage(
            items=[
                PolicyOption(
                    id=uid,
                    name=name,
                    version=version,
                    allowed_output_paths=sorted(projector.catalog(output_schema)),
                )
                for uid, name, version, output_schema in rows
            ],
            total=total or 0,
        )
