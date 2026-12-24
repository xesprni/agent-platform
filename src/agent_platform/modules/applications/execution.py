"""Worker当前应用授权检查；接受来源凭据仅追溯，普通轮换不取消运行。"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.constants import ApplicationScope
from agent_platform.modules.applications.models import (
    Application,
    ApplicationPolicyGrant,
    RunAccessContext,
)
from agent_platform.modules.applications.projection import BusinessResultReader
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext


class ApplicationExecutionGuard:
    """领取后与连接器实际借用前复核；不声称能回滚检查前已发出的动作。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def check(self, context: ExecutionContext) -> bool:
        """返回该运行是否经已登记的应用策略授权；应用无关联或撤权时拒绝。"""
        return await self._check(context, sending_result=False)

    async def check_delivery(self, context: ExecutionContext) -> None:
        """终态投递仍复核当前应用、服务身份和策略授权；本方法本身不授予发送。"""
        await self._check(context, sending_result=True)

    @staticmethod
    async def propagate_to_workflow_child(
        session: AsyncSession, parent_run_id: int, child: Run
    ) -> bool:
        """将外部应用的固定授权复制到可信 Workflow 子运行。

        子运行只在同一父节点接受事务中创建，并由 ``workflow:parent``
        快照建立调用链。复制的是接受时的上限，不读取或扩大应用当前权限。
        """
        fixed = await session.scalar(
            select(RunAccessContext).where(RunAccessContext.run_id == parent_run_id)
        )
        if fixed is None:
            return False
        existing = await session.get(RunAccessContext, child.id)
        if existing is not None:
            # Idempotent acceptance may encounter an existing child marker,
            # but it must represent the same parent authorization. Never let a
            # stale marker silently widen tenant, policy, scope, or deadline.
            if (
                existing.tenant_id != fixed.tenant_id
                or existing.application_id != fixed.application_id
                or existing.policy_id != fixed.policy_id
                or existing.scopes != fixed.scopes
                or existing.allowed_output_paths != fixed.allowed_output_paths
                or existing.fixed_projection != fixed.fixed_projection
                or existing.budgets != fixed.budgets
            ):
                raise DomainError("APPLICATION_ACCESS_REVOKED", "子运行固定授权不一致", 403)
            if fixed.deadline and existing.deadline > fixed.deadline:
                existing.deadline = fixed.deadline
            if child.deadline and existing.deadline > aware(child.deadline):
                existing.deadline = aware(child.deadline)
            return True
        child_deadline = aware(child.deadline) if child.deadline else None
        fixed_deadline = aware(fixed.deadline) if fixed.deadline else None
        if fixed_deadline and child_deadline:
            child_deadline = min(child_deadline, fixed_deadline)
        else:
            child_deadline = child_deadline or fixed_deadline
        if child_deadline is not None:
            child.deadline = child_deadline
        session.add(
            RunAccessContext(
                run_id=child.id,
                tenant_id=fixed.tenant_id,
                application_id=fixed.application_id,
                credential_id=fixed.credential_id,
                policy_id=fixed.policy_id,
                authz_revision=fixed.authz_revision,
                scopes=list(fixed.scopes),
                allowed_output_paths=list(fixed.allowed_output_paths),
                fixed_projection=dict(fixed.fixed_projection),
                budgets=dict(fixed.budgets),
                deadline=child_deadline,
            )
        )
        return True

    async def _check(self, context: ExecutionContext, *, sending_result: bool) -> bool:
        async with self.database.sessions() as session:
            return await self.check_in_session(session, context, sending_result=sending_result)

    async def check_in_session(
        self, session: AsyncSession, context: ExecutionContext, *, sending_result: bool
    ) -> bool:
        """与凭据解析共用一次短会话，发送前仍按当前状态重验。"""
        association = (
            await session.execute(
                select(
                    RunAccessContext, Application, Run, func.json_length(Run.bundle, "$.operations")
                ).options(
                    load_only(RunAccessContext.policy_id, RunAccessContext.fixed_projection,
                              RunAccessContext.scopes, RunAccessContext.deadline),
                    load_only(Application.enabled, Application.service_identity_id, Application.scopes),
                    load_only(Run.kind, Run.mode, Run.policy_version, Run.policy_id, Run.actor_id,
                              Run.client_id, Run.deadline),
                )
                .join(Application, Application.id == RunAccessContext.application_id)
                .join(Run, Run.id == RunAccessContext.run_id)
                .where(
                    Run.uid == parse_public_uid(context.run_id),
                    Run.tenant_id == context.tenant_id,
                    RunAccessContext.tenant_id == context.tenant_id,
                    Application.tenant_id == context.tenant_id,
                )
            )
        ).one_or_none()
        if association is None:
            identity = await session.scalar(
                select(Identity).where(
                    Identity.uid == parse_public_uid(context.actor_id),
                    Identity.tenant_id == context.tenant_id,
                )
            )
            if identity is not None and identity.service_purpose == "application":
                from agent_platform.modules.bots.access import application_run

                return await application_run(session, context, identity)
            return False
        fixed, application, run, operation_count = association
        identity = await session.scalar(
            select(Identity).where(
                Identity.id == application.service_identity_id,
                Identity.uid == parse_public_uid(context.actor_id),
                Identity.tenant_id == context.tenant_id,
                Identity.service_purpose == "application",
                Identity.kind == "service",
                Identity.enabled.is_(True),
            )
        )
        policy = await session.scalar(
            select(Policy.id).where(
                Policy.id == fixed.policy_id,
                Policy.tenant_id == context.tenant_id,
                Policy.deleted_at.is_(None),
                Policy.active_version.is_not(None),
            )
        )
        try:
            simplified = BusinessResultReader.is_business_mode(fixed.fixed_projection)
        except DomainError:
            raise DomainError(
                "APPLICATION_ACCESS_REVOKED", "应用运行固定模式不可确认", 403
            ) from None
        # Workflow 子节点沿用父应用的固定授权上下文。子节点本身是内部
        # RULE/AGENT 运行，不能被普通在线规则条件误判为授权丢失。
        workflow_child = await session.scalar(
            select(RunSnapshot.id).where(
                RunSnapshot.run_id == run.id,
                RunSnapshot.snapshot_key == "workflow:parent",
            )
        )
        nested_workflow = workflow_child is not None
        legacy_allowed = True
        if not simplified:
            grant = await session.scalar(
                select(ApplicationPolicyGrant).where(
                    ApplicationPolicyGrant.application_id == application.id,
                    ApplicationPolicyGrant.policy_id == fixed.policy_id,
                )
            )
            legacy_allowed = (
                grant is not None
                and grant.can_execute
                and ApplicationScope.EXECUTE in application.scopes
                and ApplicationScope.EXECUTE in fixed.scopes
            )
        if (
            not application.enabled
            or identity is None
            or policy is None
            or not legacy_allowed
            or (
                not nested_workflow
                and (
                    run.kind != "RULE"
                    or run.mode != "ONLINE"
                    or run.policy_version is None
                    or run.policy_id != fixed.policy_id
                )
            )
            or run.actor_id != application.service_identity_id
            or run.client_id != application.service_identity_id
            or run.deadline is None
            or aware(run.deadline) != aware(fixed.deadline)
        ):
            raise DomainError("APPLICATION_ACCESS_REVOKED", "应用当前执行授权已撤销", 403)
        actor = await AuthorizationReader(session).actor(identity)
        if sending_result:
            # 终态意图另有独立租约；不为投递身份注入在线执行或取数权限。
            if Permission.EXECUTE not in actor.permissions:
                raise DomainError("APPLICATION_ACCESS_REVOKED", "应用服务身份已撤销", 403)
            return True
        if context.deadline is None or aware(context.deadline) != aware(fixed.deadline):
            raise DomainError("APPLICATION_ACCESS_REVOKED", "应用运行固定期限不一致", 403)
        if fixed.deadline <= await database_now(session):
            raise DomainError("DEADLINE_EXCEEDED", "应用运行已超过固定截止时间", 409)
        if Permission.EXECUTE not in actor.permissions & context.permissions:
            raise DomainError("APPLICATION_ACCESS_REVOKED", "应用服务身份执行能力已撤销", 403)
        if (
            operation_count
            and Permission.DATA_READ not in actor.permissions & context.permissions
        ):
            raise DomainError("APPLICATION_ACCESS_REVOKED", "应用服务身份取数能力已撤销", 403)
        return True
