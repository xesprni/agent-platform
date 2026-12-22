"""按执行业务编号读取正式评估；编号只表达筛选，身份范围仍由运行服务决定。"""

from dataclasses import dataclass
from typing import Final

from pydantic import Field
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Load

from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.business_identity import BusinessId, BusinessIdErrorCode
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.read_models import PublicRunResult, public_run_result
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import RunKind


class BusinessEvaluationLimits:
    """业务详情查询的固定分页预算及场景协议上限。"""

    MAX_SCENARIO_LENGTH: Final = 120
    DEFAULT_PAGE_SIZE: Final = 30
    MAX_PAGE_SIZE: Final = 100


class BusinessEvaluationSelection(StrictModel):
    """同租户内场景与业务编号精确选择，不接受可信身份参数。"""

    scenario: str = Field(min_length=1, max_length=BusinessEvaluationLimits.MAX_SCENARIO_LENGTH)
    business_id: BusinessId


class BusinessEvaluationQuery(BusinessEvaluationSelection):
    """有界历史分页，编号重复代表多次独立评估，不是请求冲突。"""

    limit: int = Field(
        default=BusinessEvaluationLimits.DEFAULT_PAGE_SIZE,
        ge=1,
        le=BusinessEvaluationLimits.MAX_PAGE_SIZE,
    )
    offset: int = Field(default=0, ge=0)


@dataclass(frozen=True, kw_only=True)
class BusinessEvaluationPage:
    """分页公开结果，不向协议入口泄漏 ORM 实体或敏感延迟字段。"""

    items: tuple[PublicRunResult, ...]
    total: int


class BusinessEvaluationReader:
    """使用调用者短 Session；不提交写入、不加载大证据，也不调用外部系统。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _condition(query: BusinessEvaluationSelection, actor: Actor) -> ColumnElement[bool]:
        actor.require(Permission.READ)
        return and_(
            RunService.visible_condition(actor),
            Run.kind == RunKind.RULE,
            Run.scenario == query.scenario,
            Run.business_id == query.business_id,
        )

    @staticmethod
    def _projection() -> Load:
        """只读公开列；未来误用 bundle/inputs 时直接报错，避免隐含 N+1。"""
        return Load(Run).load_only(
            Run.id,
            Run.uid,
            Run.request_id,
            Run.business_id,
            Run.request_trace_id,
            Run.scenario,
            Run.kind,
            Run.mode,
            Run.policy_id,
            Run.policy_version,
            Run.rollout_decision,
            Run.bundle_digest,
            Run.status,
            Run.attempt,
            Run.result,
            Run.fallback_result,
            Run.error,
            Run.created_at,
            Run.completed_at,
            Run.deadline,
            raiseload=True,
        )

    async def list(self, query: BusinessEvaluationQuery, actor: Actor) -> BusinessEvaluationPage:
        """返回最新提交在前的有界历史，列表与总数使用完全相同的可见条件。"""
        condition = self._condition(query, actor)
        rows = await self.session.execute(
            select(Run, Policy.uid)
            .outerjoin(Policy, Policy.id == Run.policy_id)
            .options(self._projection())
            .where(condition)
            .order_by(Run.created_at.desc(), Run.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
        items = tuple(public_run_result(row, policy_uid) for row, policy_uid in rows)
        total = await self.session.scalar(select(func.count()).select_from(Run).where(condition))
        return BusinessEvaluationPage(items=items, total=total or 0)

    async def latest(self, query: BusinessEvaluationSelection, actor: Actor) -> PublicRunResult:
        """读取最新一次提交，保留排队/失败等真实状态，不回退到较早成功结果。"""
        row = (
            await self.session.execute(
                select(Run, Policy.uid)
                .outerjoin(Policy, Policy.id == Run.policy_id)
                .options(self._projection())
                .where(self._condition(query, actor))
                .order_by(Run.created_at.desc(), Run.id.desc())
                .limit(1)
            )
        ).first()
        if row is None:
            raise DomainError(
                BusinessIdErrorCode.EVALUATION_NOT_FOUND, "该业务 ID 没有可见的正式评估", 404
            )
        return public_run_result(row[0], row[1])
