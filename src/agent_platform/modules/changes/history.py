"""读取不可变人工审核事实；历史批准不会被解释为当前草稿的授权。"""

from datetime import datetime

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import Change, Review
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class ReviewHistoryQuery(StrictModel):
    """以候选为范围分页，唯一索引 change_id/revision 支持稳定顺序。"""

    change_id: str
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class ReviewHistoryItem(StrictModel):
    """审核内容摘要和真实人工身份；不携带源数据或完整检查报告。"""

    id: str
    revision: int
    content_digest: str
    base_version: int | None
    report_digest: str | None
    decision: str
    reason: str | None
    reviewer_id: str
    reviewed_at: datetime
    matches_current_content: bool


class ReviewHistoryResponse(StrictModel):
    """当前内容匹配仅表示版本绑定相同，不承诺仍满足发布门禁。"""

    change_id: str
    policy_id: str
    current_revision: int
    current_status: str
    origin: str
    items: list[ReviewHistoryItem]
    total: int


class ReviewHistoryService:
    """在同一只读事务中取得候选身份、数量与有界审核列表。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, query: ReviewHistoryQuery, actor: Actor) -> ReviewHistoryResponse:
        """先校验租户与读取能力；不能凭 Review 的无租户外键直接查询。"""
        actor.require(Permission.READ)
        # 画布 bundle 可能较大，历史列表只读取摘要绑定所需列。
        change = (
            await self.session.execute(
                select(
                    Change.id,
                    Change.uid,
                    Policy.uid.label("policy_uid"),
                    Change.revision,
                    Change.status,
                    Change.origin,
                    Change.content_digest,
                    Change.base_version,
                    Change.check_report,
                )
                .join(Policy, Policy.id == Change.policy_id)
                .where(
                    Change.uid == parse_public_uid(query.change_id),
                    Change.tenant_id == actor.tenant_id,
                )
            )
        ).one_or_none()
        if change is None:
            raise DomainError("NOT_FOUND", "候选不存在", 404)
        condition = Review.change_id == change.id
        total = await self.session.scalar(select(func.count()).select_from(Review).where(condition))
        rows = (
            await self.session.execute(
                select(Review, Identity.uid)
                .join(Identity, Identity.id == Review.reviewer_id)
                .where(condition)
                .order_by(Review.revision.desc())
                .offset(query.offset)
                .limit(query.limit)
            )
        ).all()
        report_digest = digest(change.check_report) if change.check_report is not None else None
        return ReviewHistoryResponse(
            change_id=change.uid,
            policy_id=change.policy_uid,
            current_revision=change.revision,
            current_status=change.status,
            origin=change.origin,
            items=[
                ReviewHistoryItem(
                    id=row.uid,
                    revision=row.revision,
                    content_digest=row.content_digest,
                    base_version=row.base_version,
                    report_digest=row.report_digest,
                    decision=row.decision,
                    reason=row.reason,
                    reviewer_id=reviewer_uid,
                    reviewed_at=aware(row.reviewed_at),
                    matches_current_content=(
                        row.revision == change.revision
                        and row.content_digest == change.content_digest
                        and row.base_version == change.base_version
                        and row.report_digest is not None
                        and row.report_digest == report_digest
                    ),
                )
                for row, reviewer_uid in rows
            ],
            total=total or 0,
        )
