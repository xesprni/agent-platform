"""实例管理复用Workflow和应用授权；事件接受不另建运行状态机。"""
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.evaluations import ApplicationEvaluationService
from agent_platform.modules.applications.models import Application
from agent_platform.modules.applications.schemas import (
    ApplicationAccessContext,
    EvaluationSummary,
    ExternalEvaluationCommand,
)
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.lifecycle import (
    require_policy_available,
    require_policy_executable,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunOrigin, RunSourceKind
from agent_platform.modules.workflow_triggers.models import WorkflowTrigger, WorkflowTriggerRun
from agent_platform.modules.workflow_triggers.schemas import (
    CreateWorkflowTrigger,
    TriggerKind,
    UpdateWorkflowTrigger,
    WorkflowTriggerPage,
    WorkflowTriggerView,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


@dataclass(frozen=True, kw_only=True)
class TriggerAcceptance:
    """应用锁之后锁入口；暂停更新等待同一行，已接受运行不被追溯取消。"""
    uid: str
    revision: int
    application_id: int
    policy_id: int
    kind: TriggerKind

    @property
    def origin(self) -> RunOrigin:
        """调用方不能伪造来源种类。"""
        return RunOrigin(kind=RunSourceKind.HTTP if self.kind == "HTTP" else RunSourceKind.WEBSOCKET)

    async def check(self, session: AsyncSession, access: ApplicationAccessContext) -> None:
        """接受事务内重读状态，配置变化后拒绝继续使用旧读取结果。"""
        row = await session.scalar(select(WorkflowTrigger).where(
            WorkflowTrigger.uid == self.uid, WorkflowTrigger.tenant_id == access.actor.tenant_id,
            WorkflowTrigger.application_id == access.application_id,
        ).with_for_update().execution_options(populate_existing=True))
        if row is None or access.application_id != self.application_id:
            raise DomainError("TRIGGER_NOT_FOUND", "触发器不存在或不可用", 404)
        if not row.enabled:
            raise DomainError("TRIGGER_DISABLED", "触发器已暂停", 409)
        if row.revision != self.revision or row.kind != self.kind or row.policy_id != self.policy_id:
            raise DomainError("TRIGGER_CHANGED", "触发器配置已变化，请重新提交原请求", 409)

    async def record(self, session: AsyncSession, run: Run, *, is_new: bool) -> None:
        """实例归属与Run原子落库；同应用request_id不能认领其他实例的旧运行。"""
        row = await session.scalar(select(WorkflowTrigger).where(WorkflowTrigger.uid == self.uid))
        if row is None:
            raise DomainError("TRIGGER_NOT_FOUND", "触发器不存在", 404)
        previous = await session.get(WorkflowTriggerRun, run.id)
        if previous is not None:
            if previous.trigger_id != row.id:
                raise DomainError("IDEMPOTENCY_CONFLICT", "请求标识已属于其他触发器", 409)
            return
        # 旧开放API创建的幂等运行也不能被后来创建的触发器认领。
        if not is_new:
            raise DomainError("IDEMPOTENCY_CONFLICT", "请求标识已用于其他入口", 409)
        session.add(WorkflowTriggerRun(run_id=run.id, trigger_id=row.id, trigger_revision=self.revision))


class WorkflowTriggerService:
    """目录与资料管理只保存引用；所有工具、策略、Skill和MCP仍由Workflow编排。"""
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _get(self, uid: str, actor: Actor, *, lock: bool = False) -> WorkflowTrigger:
        query = select(WorkflowTrigger).where(WorkflowTrigger.uid == parse_public_uid(uid), WorkflowTrigger.tenant_id == actor.tenant_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("TRIGGER_NOT_FOUND", "触发器不存在", 404)
        return row

    async def _targets(self, row: WorkflowTrigger, *, enabling: bool) -> tuple[Policy, Application]:
        policy = await self.session.scalar(select(Policy).where(Policy.id == row.policy_id, Policy.tenant_id == row.tenant_id))
        application = await self.session.scalar(select(Application).where(Application.id == row.application_id, Application.tenant_id == row.tenant_id))
        if policy is None or application is None:
            raise DomainError("TRIGGER_TARGET_UNAVAILABLE", "Workflow或接入应用不可用", 409)
        if enabling:
            require_policy_executable(policy)
            if policy.active_version is None:
                raise DomainError("POLICY_NOT_PUBLISHED", "请先发布Workflow再启用触发器", 409)
            if not application.enabled:
                raise DomainError("APPLICATION_DISABLED", "接入应用已停用", 409)
        return policy, application

    @staticmethod
    def view(row: WorkflowTrigger, policy: Policy, application: Application) -> WorkflowTriggerView:
        """地址只由可信公开编号生成，响应永不读取应用凭据。"""
        return WorkflowTriggerView(id=row.uid, kind=row.kind, name=row.name, description=row.description,
            policy_id=policy.uid, policy_name=policy.name, application_id=application.uid,
            application_name=application.name, enabled=row.enabled, revision=row.revision,
            endpoint=f"/rpc-api/riskcenter/workflow-triggers/{row.uid}/{'invoke' if row.kind == 'HTTP' else 'ws'}",
            created_at=row.created_at, updated_at=row.updated_at)

    async def page(self, actor: Actor, kind: TriggerKind, *, limit: int, offset: int) -> WorkflowTriggerPage:
        """类别及租户在分页和计数之前同时过滤，目标名称用单次连接查询。"""
        actor.require(Permission.READ)
        condition = (WorkflowTrigger.tenant_id == actor.tenant_id, WorkflowTrigger.kind == kind)
        total = await self.session.scalar(select(func.count()).select_from(WorkflowTrigger).where(*condition)) or 0
        rows = (await self.session.execute(select(WorkflowTrigger, Policy, Application)
            .join(Policy, Policy.id == WorkflowTrigger.policy_id).join(Application, Application.id == WorkflowTrigger.application_id)
            .where(*condition).order_by(WorkflowTrigger.created_at.desc(), WorkflowTrigger.id.desc()).limit(limit).offset(offset))).all()
        return WorkflowTriggerPage(items=[self.view(row, policy, app) for row, policy, app in rows], total=total)

    async def detail(self, uid: str, actor: Actor) -> WorkflowTriggerView:
        """读取本租户实例的固定Workflow、应用和调用地址。"""
        actor.require(Permission.READ)
        row = await self._get(uid, actor)
        return self.view(row, *(await self._targets(row, enabling=False)))

    async def create(self, command: CreateWorkflowTrigger, actor: Actor) -> WorkflowTriggerView:
        """创建不签发凭据、不自动授权工具、不发布Workflow。"""
        actor.require(Permission.APPLICATIONS_MANAGE)
        creation_key = digest([actor.tenant_id, actor.id, str(command.operation_id)])
        input_digest = digest(command.model_dump(mode="json"))
        existing = await self.session.scalar(select(WorkflowTrigger).where(WorkflowTrigger.creation_key == creation_key))
        if existing is not None:
            if existing.creation_input_digest != input_digest:
                raise DomainError("IDEMPOTENCY_CONFLICT", "同一创建标识不能修改原始参数", 409)
            return self.view(existing, *(await self._targets(existing, enabling=False)))
        policy = await self.session.scalar(select(Policy).where(Policy.uid == str(command.policy_id), Policy.tenant_id == actor.tenant_id))
        app = await self.session.scalar(select(Application).where(Application.uid == str(command.application_id), Application.tenant_id == actor.tenant_id))
        if policy is None or app is None:
            raise DomainError("TRIGGER_TARGET_UNAVAILABLE", "请选择本租户的Workflow和接入应用", 404)
        require_policy_available(policy)
        row = WorkflowTrigger(tenant_id=actor.tenant_id, creation_key=creation_key, creation_input_digest=input_digest, kind=command.kind, name=command.name,
            description=command.description, policy_id=policy.id, application_id=app.id, enabled=command.enabled)
        await self._targets(row, enabling=command.enabled)
        self.session.add(row)
        await self.session.flush()
        record_audit(self.session, actor, AuditEvent(action="workflow_trigger.created", resource_id=row.uid,
            payload={"kind": row.kind, "policy_id": policy.uid, "application_id": app.uid}))
        await self.session.commit()
        return self.view(row, policy, app)

    async def update(self, uid: str, command: UpdateWorkflowTrigger, actor: Actor) -> WorkflowTriggerView:
        """CAS资料更新与启停；不能修改原实例的Workflow/应用绑定。"""
        actor.require(Permission.APPLICATIONS_MANAGE)
        row = await self._get(uid, actor, lock=True)
        if row.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "触发器已更新，请刷新后重试", 409)
        targets = await self._targets(row, enabling=command.enabled)
        row.name, row.description, row.enabled = command.name, command.description, command.enabled
        row.revision += 1
        row.updated_at = utcnow()
        record_audit(self.session, actor, AuditEvent(action="workflow_trigger.updated", resource_id=row.uid,
            payload={"revision": row.revision, "enabled": row.enabled}))
        await self.session.commit()
        return self.view(row, *targets)

    async def history(self, uid: str, actor: Actor, *, limit: int, offset: int) -> dict[str, object]:
        """仅返回运行摘要；输入和逐节点证据沿运行模块原权限读取。"""
        actor.require(Permission.READ)
        row = await self._get(uid, actor)
        condition = (WorkflowTriggerRun.trigger_id == row.id, Run.tenant_id == actor.tenant_id)
        base = select(Run.uid, Run.status, Run.created_at, Run.policy_version).join(WorkflowTriggerRun, WorkflowTriggerRun.run_id == Run.id).where(*condition)
        total = await self.session.scalar(select(func.count()).select_from(base.subquery())) or 0
        records = (await self.session.execute(base.order_by(Run.id.desc()).limit(limit).offset(offset))).all()
        return {"items": [{"id": r.uid, "status": r.status, "created_at": r.created_at, "policy_version": r.policy_version} for r in records], "total": total}


class WorkflowEventService:
    """HTTP和WebSocket共用同一幂等、应用预算、发布及暂停检查。"""
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings

    async def prepare(self, uid: str, kind: TriggerKind, access: ApplicationAccessContext) -> tuple[str, TriggerAcceptance]:
        """先固定目标，再在接受事务内复核入口；客户端不能换Workflow。"""
        async with self.database.sessions() as session:
            result = (await session.execute(select(WorkflowTrigger, Policy.uid).join(Policy, Policy.id == WorkflowTrigger.policy_id).where(
                WorkflowTrigger.uid == parse_public_uid(uid), WorkflowTrigger.tenant_id == access.actor.tenant_id,
                WorkflowTrigger.application_id == access.application_id, WorkflowTrigger.kind == kind,
            ))).one_or_none()
            if result is None:
                raise DomainError("TRIGGER_NOT_FOUND", "触发器不存在或不可用", 404)
            row, policy_uid = result
            if not row.enabled:
                raise DomainError("TRIGGER_DISABLED", "触发器已暂停", 409)
            gate = TriggerAcceptance(uid=row.uid, revision=row.revision, application_id=row.application_id, policy_id=row.policy_id, kind=kind)
        return policy_uid, gate

    async def invoke(self, uid: str, kind: TriggerKind, command: ExternalEvaluationCommand, access: ApplicationAccessContext) -> EvaluationSummary:
        """同一应用内request_id幂等；换入口不能转移已存在运行的归属。"""
        policy_uid, gate = await self.prepare(uid, kind, access)
        return await ApplicationEvaluationService(self.database, self.settings).accept(policy_uid, command, access, gate=gate)
