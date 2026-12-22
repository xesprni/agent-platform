"""流程状态控制与操作日志；复用发布版本、父行锁和原审计事实。"""

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.business_domain import SetWorkflowDomainCommand
from agent_platform.modules.policies.lifecycle import WorkflowStatus
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.read_models import UtcDatetime


class WorkflowStateCommand(BaseModel):
    """状态修改必须携带所见版本与状态修订，失败后重读而不覆盖他人操作。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(ge=1)
    expected_active_version: int = Field(ge=1)
    paused: bool
    reason: str = Field(min_length=1, max_length=2000)


class WorkflowOperation(BaseModel):
    """操作日志只输出身份、动作、结果与时间，不携带候选正文。"""

    id: str
    action: str
    actor: str | None
    outcome: str
    created_at: UtcDatetime


class WorkflowManagement:
    """只控制入口状态；发布检查和人工审批继续由 RuleService 负责。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.rules = RuleService(session, settings)

    async def set_domain(self, policy_id: str, command: SetWorkflowDomainCommand, actor: Actor) -> Policy:
        """在租户父流程行锁内确认所见分类，仅修改目录归属并记录操作人。"""
        actor.require(Permission.EDIT)
        policy = await self.rules.require_policy(policy_id, actor, lock=True)
        if policy.business_domain != command.expected_business_domain:
            raise DomainError("REVISION_CONFLICT", "流程业务域已变更，请刷新后重试", 409)
        if policy.business_domain == command.business_domain:
            return policy
        previous = policy.business_domain
        policy.business_domain = command.business_domain.value
        record_audit(
            self.session, actor,
            AuditEvent(action="policy.business_domain.update", resource_id=policy.uid,
                       payload={"previous_domain": previous, "business_domain": policy.business_domain}),
        )
        await self.session.commit()
        return policy

    async def set_state(
        self, policy_id: str, command: WorkflowStateCommand, actor: Actor
    ) -> Policy:
        """状态与审计原子提交；仅拦截接受在本次提交之后的新正式运行。"""
        actor.require(Permission.PUBLISH)
        policy = await self.rules.require_policy(policy_id, actor, lock=True)
        if policy.active_version is None:
            raise DomainError(
                "POLICY_NOT_PUBLISHED", "未发布流程不能暂停或恢复，请先发布已审核版本", 409
            )
        if (
            policy.lifecycle_revision != command.expected_revision
            or policy.active_version != command.expected_active_version
        ):
            raise DomainError("REVISION_CONFLICT", "流程状态或发布版本已变化，请刷新后重试", 409)
        if policy.paused == command.paused:
            return policy
        previous = WorkflowStatus.of(policy)
        policy.paused = command.paused
        policy.lifecycle_revision += 1
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="policy.pause" if command.paused else "policy.resume",
                resource_id=policy.uid,
                payload={
                    "previous_status": previous,
                    "status": WorkflowStatus.of(policy),
                    "version": policy.active_version,
                    "revision": policy.lifecycle_revision,
                    "reason": command.reason,
                },
            ),
        )
        await self.session.commit()
        return policy

    async def operations(
        self, policy_id: str, actor: Actor, *, limit: int, offset: int
    ) -> dict[str, object]:
        """单次分页联查操作者及本流程候选事件，始终限制可信租户。"""
        policy = await self.rules.get_policy(policy_id, actor)
        if not 1 <= limit <= 100 or offset < 0:
            raise DomainError("INVALID_PAGINATION", "操作日志分页参数无效", 422)
        # 审计资源号为文本，候选公开号为BINARY(16)，在SQL投影中规范转换后比较。
        candidates = select(func.bin_to_uuid(Change.uid)).where(
            Change.policy_id == policy.id, Change.tenant_id == actor.tenant_id
        )
        conditions = [
            AuditRecord.tenant_id == actor.tenant_id,
            or_(
                and_(
                    AuditRecord.resource_id == policy.uid, AuditRecord.action.startswith("policy.")
                ),
                and_(
                    AuditRecord.resource_id.in_(candidates),
                    AuditRecord.action.startswith("change."),
                ),
            ),
        ]
        rows = (
            await self.session.execute(
                select(
                    AuditRecord.uid,
                    AuditRecord.action,
                    Identity.username,
                    AuditRecord.outcome,
                    AuditRecord.created_at,
                )
                .outerjoin(
                    Identity,
                    and_(
                        Identity.id == AuditRecord.actor_id, Identity.tenant_id == actor.tenant_id
                    ),
                )
                .where(*conditions)
                .order_by(AuditRecord.created_at.desc(), AuditRecord.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
        total = await self.session.scalar(
            select(func.count()).select_from(AuditRecord).where(*conditions)
        )
        return {
            "items": [
                WorkflowOperation(
                    id=uid, action=action, actor=username, outcome=outcome, created_at=created_at
                )
                for uid, action, username, outcome, created_at in rows
            ],
            "total": total or 0,
        }
