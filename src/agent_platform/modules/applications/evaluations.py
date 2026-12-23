"""开放策略用例；复用RunService固定发布事实，授权与运行同事务接受。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from sqlalchemy import ColumnElement, and_, case, false, func, or_, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.acceptance import EvaluationAcceptanceGate
from agent_platform.modules.applications.access import ApplicationAccessService
from agent_platform.modules.applications.constants import ApplicationLimits, ApplicationScope
from agent_platform.modules.applications.models import (
    Application,
    ApplicationCredential,
    ApplicationPolicyGrant,
    ApplicationRateBucket,
    RunAccessContext,
)
from agent_platform.modules.applications.projection import (
    BusinessResultProjection,
    BusinessResultReader,
    ResultProjector,
)
from agent_platform.modules.applications.schemas import (
    ApplicationAccessContext,
    ApplicationBudgets,
    EvaluationPage,
    EvaluationQuery,
    EvaluationSummary,
    ExternalError,
    ExternalEvaluationCommand,
    ExternalEvaluationResult,
)
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.models import ApiKey, Identity
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunStatus
from agent_platform.modules.runs.schemas import (
    EvaluationCommand,
    PolicyEvaluationTarget,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.request_context import request_trace_id


def summary(run: Run, policy_uid: str) -> EvaluationSummary:
    """调用者只加载所需元数据；绝不隐式读取result或inputs。"""
    if run.policy_version is None or run.deadline is None:
        raise DomainError("RUN_METADATA_UNAVAILABLE", "固定运行元数据不可用", 503)
    return EvaluationSummary(
        run_id=run.uid,
        request_id=run.request_id,
        business_id=run.business_id,
        policy_id=policy_uid,
        policy_version=run.policy_version,
        status=run.status,
        created_at=run.created_at,
        completed_at=run.completed_at,
        deadline=run.deadline,
        result_url=f"/rpc-api/riskcenter/evaluations/{run.uid}",
    )


SUMMARY_COLUMNS = (
    Run.id,
    Run.uid,
    Run.request_id,
    Run.business_id,
    Run.policy_id,
    Run.policy_version,
    Run.status,
    Run.created_at,
    Run.completed_at,
    Run.deadline,
)


class AcceptanceRolledBack(SQLAlchemyError):
    """仅表示进入受理事务后、调用 COMMIT 之前的持久化异常。"""


class ApplicationEvaluationService:
    """不另建运行服务、队列或状态机，可信目标禁止由正文切换。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings

    @asynccontextmanager
    async def _acceptance_transaction(self) -> AsyncIterator[AsyncSession]:
        """只标识事务体的数据库错误。提交或回滚本身异常时必须保留结果未知语义。"""
        async with self.database.sessions.begin() as session:
            try:
                yield session
            except SQLAlchemyError as error:
                raise AcceptanceRolledBack() from error

    async def accept(
        self, policy_uid: str, command: ExternalEvaluationCommand, access: ApplicationAccessContext,
        *, gate: EvaluationAcceptanceGate | None = None,
    ) -> EvaluationSummary:
        """同应用保留幂等互斥。冻结配置和插入后才进入短并发检查，超限整笔回滚。"""
        async with self._acceptance_transaction() as session:
            current = await ApplicationAccessService(session, self.settings).current(
                access.proof, lock=True
            )
            if gate is not None:
                await gate.check(session, current)
            policy = await session.scalar(
                select(Policy).where(
                    Policy.uid == parse_public_uid(policy_uid),
                    Policy.tenant_id == current.actor.tenant_id,
                )
            )
            if policy is None:
                raise DomainError("POLICY_NOT_FOUND", "策略不存在或不可用", 404)
            application = await session.get(Application, current.application_id)
            if application is None:
                raise DomainError("UNAUTHENTICATED", "应用已失效", 401)
            repeated = await session.scalar(
                select(Run.id).where(
                    Run.tenant_id == current.actor.tenant_id,
                    Run.client_id == current.actor.internal_id,
                    Run.kind == "RULE",
                    Run.scenario == policy.scenario,
                    Run.request_id == command.request_id,
                )
            )
            now = await database_now(session)
            evaluation = EvaluationCommand(scenario=policy.scenario, **command.model_dump())
            run = await RunService(self.database, self.settings).accept_evaluation(
                session,
                evaluation,
                current.actor,
                origin=gate.origin if gate is not None else RunOrigin(kind=RunSourceKind.HTTP),
                target=PolicyEvaluationTarget(policy_id=policy.uid),
            )
            fixed = await session.get(RunAccessContext, run.id)
            if repeated is not None:
                if (
                    fixed is None
                    or fixed.application_id != current.application_id
                    or fixed.policy_id != policy.id
                    or fixed.tenant_id != current.actor.tenant_id
                ):
                    raise DomainError("IDEMPOTENCY_CONFLICT", "原幂等事实不属于本应用授权", 409)
            elif fixed is None:
                if run.deadline is None:
                    raise DomainError("RUN_METADATA_UNAVAILABLE", "应用运行必须有固定截止时间", 503)
                projection = BusinessResultProjection()
                run.deadline = min(
                    run.deadline, now + timedelta(seconds=current.budgets.deadline_seconds)
                )
                fixed = RunAccessContext(
                    run_id=run.id,
                    tenant_id=current.actor.tenant_id,
                    application_id=current.application_id,
                    credential_id=current.credential_id,
                    policy_id=policy.id,
                    authz_revision=application.authz_revision,
                    scopes=sorted(current.scopes),
                    allowed_output_paths=[],
                    fixed_projection=projection.model_dump(mode="json"),
                    budgets=current.budgets.model_dump(),
                    deadline=run.deadline,
                )
                session.add(fixed)
                record_audit(
                    session,
                    current.actor,
                    AuditEvent(
                        action="security.application.evaluation_accepted",
                        application_id=current.proof.application_uid,
                        resource_id=run.uid,
                        payload={
                            "application_id": current.proof.application_uid,
                            "policy_id": policy.uid,
                        },
                    ),
                )
            if gate is not None:
                await gate.record(session, run, is_new=repeated is None)
            await session.flush()
            if repeated is None:
                await self._check_capacity(session, current, run.id)
            result = summary(run, policy.uid)
        if repeated is None:
            self.database.wake_run(run.kind, run.uid)
        return result

    @staticmethod
    async def _check_capacity(
        session: AsyncSession, access: ApplicationAccessContext, run_id: int
    ) -> None:
        """READ COMMITTED 下锁后新语句读取所有已提交和本事务的事实。

        仅在提交前串行化最后一次计数，专用互斥行不参与令牌补充和扣减。
        不能使用 Redis 短租约代替事务锁，进程挂起或回滚也必须保持上限。
        """
        key = ApplicationLimits.ADMISSION_GATE
        await session.execute(
            mysql_insert(ApplicationRateBucket)
            .values(key=key, tokens=0)
            .on_duplicate_key_update(key=ApplicationRateBucket.key)
        )
        tenant = RunAccessContext.tenant_id == access.actor.tenant_id
        application = and_(tenant, RunAccessContext.application_id == access.application_id)
        counts = (await session.execute(
            select(
                func.count(),
                func.count(case((tenant, 1))),
                func.count(case((application, 1))),
            ).select_from(RunAccessContext)
            .join(Run, Run.id == RunAccessContext.run_id)
            .where(
                RunAccessContext.deadline > func.utc_timestamp(6),
                RunAccessContext.run_id != run_id,
                Run.status.not_in(TERMINAL_STATUSES),
            )
        )).one()
        if (counts[0] >= ApplicationLimits.GLOBAL_CONCURRENT
                or counts[1] >= ApplicationLimits.TENANT_CONCURRENT
                or counts[2] >= access.budgets.max_concurrent):
            raise DomainError("APPLICATION_CONCURRENCY_LIMIT", "受理中运行已达到共享并发上限", 429)

    async def page(
        self, query: EvaluationQuery, access: ApplicationAccessContext
    ) -> EvaluationPage:
        """列表和计数共用同租户、本应用、当前具体策略读取授权，结果正文不加载。"""
        async with self.database.sessions() as session:
            conditions = self._visible(access)
            if query.policy_id is not None:
                conditions.append(Policy.uid == str(query.policy_id))
            if query.request_id is not None:
                conditions.append(Run.request_id == query.request_id)
            if query.business_id is not None:
                conditions.append(Run.business_id == query.business_id)
            if query.status is not None:
                conditions.append(Run.status == query.status)
            base = (
                select(Run, Policy.uid)
                .join(RunAccessContext, RunAccessContext.run_id == Run.id)
                .join(Policy, Policy.id == RunAccessContext.policy_id)
                .outerjoin(
                    ApplicationPolicyGrant,
                    (ApplicationPolicyGrant.application_id == RunAccessContext.application_id)
                    & (ApplicationPolicyGrant.policy_id == RunAccessContext.policy_id),
                )
                .where(*conditions)
            )
            total = await session.scalar(
                select(func.count()).select_from(base.with_only_columns(Run.id).subquery())
            )
            rows = (
                await session.execute(
                    base.options(load_only(*SUMMARY_COLUMNS))
                    .order_by(Run.created_at.desc(), Run.id.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            return EvaluationPage(items=[summary(run, uid) for run, uid in rows], total=total or 0)

    async def detail(self, uid: str, access: ApplicationAccessContext) -> ExternalEvaluationResult:
        """成功结果按接受字段与当前字段交集重建；撤权后无原文降级。"""
        async with self.database.sessions() as session:
            row = (
                await session.execute(
                    select(Run, RunAccessContext, ApplicationPolicyGrant, Policy.uid)
                    .join(RunAccessContext, RunAccessContext.run_id == Run.id)
                    .join(Policy, Policy.id == RunAccessContext.policy_id)
                    .outerjoin(
                        ApplicationPolicyGrant,
                        (ApplicationPolicyGrant.application_id == RunAccessContext.application_id)
                        & (ApplicationPolicyGrant.policy_id == RunAccessContext.policy_id),
                    )
                    .where(*self._visible(access), Run.uid == parse_public_uid(uid))
                    .options(load_only(*SUMMARY_COLUMNS, Run.result))
                )
            ).one_or_none()
            if row is None:
                raise DomainError("RUN_NOT_FOUND", "运行不存在", 404)
            run, fixed, grant, policy_uid = row
            result = None
            error = None
            if run.status == RunStatus.SUCCEEDED:
                if not isinstance(run.result, dict):
                    raise DomainError(
                        "RESULT_PROJECTION_UNAVAILABLE", "固定结果投影无法安全读取", 503
                    )
                accepted = ApplicationBudgets.model_validate(fixed.budgets)
                maximum = min(accepted.max_result_bytes, access.budgets.max_result_bytes)
                if BusinessResultReader.is_business_mode(fixed.fixed_projection):
                    result = BusinessResultReader.read(run.result, fixed.fixed_projection, maximum)
                else:
                    if grant is None or not grant.can_read:
                        raise DomainError("RUN_NOT_FOUND", "运行不存在", 404)
                    result = ResultProjector().project(
                        run.result,
                        fixed.fixed_projection,
                        set(fixed.allowed_output_paths) & set(grant.allowed_output_paths),
                        maximum,
                    )
            elif run.status in TERMINAL_STATUSES and run.status != RunStatus.SUCCEEDED:
                # 不读取持久内部error正文，外部只能观察真实业务状态与稳定分类。
                error = ExternalError(code=f"EVALUATION_{run.status}", message="策略运行未成功完成")
            return ExternalEvaluationResult(
                **summary(run, policy_uid).model_dump(),
                result=result,
                error=error,
                trace_id=request_trace_id.get(),
            )

    @staticmethod
    def _visible(access: ApplicationAccessContext) -> list[ColumnElement[bool]]:
        """同一条件用于列表、计数和详情；旧无应用归属运行自然不可见。"""
        # 只复用本次请求已认证的身份。SQL 仍同时过滤凭据轮换、服务停用及当前归属。
        valid = (
            select(Application.id)
            .join(ApplicationCredential, ApplicationCredential.application_id == Application.id)
            .join(ApiKey, ApiKey.id == ApplicationCredential.api_key_id)
            .join(Identity, Identity.id == Application.service_identity_id)
            .where(
                Application.id == access.application_id,
                Application.tenant_id == access.actor.tenant_id,
                Application.enabled.is_(True),
                Application.uid == parse_public_uid(access.proof.application_uid),
                ApplicationCredential.id == access.credential_id,
                ApplicationCredential.uid == parse_public_uid(access.proof.credential_uid),
                ApplicationCredential.enabled.is_(True),
                ApplicationCredential.revoked_at.is_(None),
                or_(ApplicationCredential.expires_at.is_(None),
                    ApplicationCredential.expires_at > func.utc_timestamp(6)),
                ApiKey.identity_id == access.actor.internal_id,
                ApiKey.enabled.is_(True),
                ApiKey.token_hash == access.proof.token_hash,
                Identity.id == access.actor.internal_id,
                Identity.tenant_id == access.actor.tenant_id,
                Identity.kind == "service",
                Identity.service_purpose == "application",
                Identity.enabled.is_(True),
            ).exists()
        )
        return [
            valid,
            Run.tenant_id == access.actor.tenant_id,
            RunAccessContext.tenant_id == access.actor.tenant_id,
            RunAccessContext.application_id == access.application_id,
            Policy.tenant_id == access.actor.tenant_id,
            or_(
                and_(
                    RunAccessContext.fixed_projection["mode"].as_string() == "business_result",
                    RunAccessContext.fixed_projection["version"].as_integer() == 2,
                ),
                and_(
                    ApplicationPolicyGrant.can_read.is_(True),
                    select(Application.id).where(
                        Application.id == access.application_id,
                        func.json_contains(Application.scopes, func.json_quote(ApplicationScope.READ)) == 1,
                    ).exists(),
                )
                if ApplicationScope.READ in access.legacy_scopes
                else false(),
            ),
            Run.kind == "RULE",
            Run.mode == "ONLINE",
            Run.actor_id == access.actor.internal_id,
            Run.client_id == access.actor.internal_id,
            Run.policy_id == RunAccessContext.policy_id,
        ]
