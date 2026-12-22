"""消息一对多关联的过滤与摘要；物理消息行和原文体积不得重复计数。"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, case, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaTrigger
from agent_platform.modules.messages.schemas import MessageQuery, MessageResponse
from agent_platform.modules.policies.models import Policy


def route_conditions(
    query: MessageQuery, tenant_id: str, *, include_status: bool = True
) -> list[ColumnElement[bool]]:
    """同一个 EXISTS 内组合策略、触发器与状态，禁止不同分支分别满足过滤。"""
    conditions: list[ColumnElement[bool]] = [KafkaMessageRoute.tenant_id == tenant_id]
    if query.policy_id:
        conditions.append(
            KafkaMessageRoute.policy_id.in_(
                select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id))
            )
        )
    if query.trigger_id:
        conditions.append(
            KafkaMessageRoute.trigger_id.in_(
                select(KafkaTrigger.id).where(
                    KafkaTrigger.uid == parse_public_uid(query.trigger_id)
                )
            )
        )
    if query.route_id:
        conditions.append(KafkaMessageRoute.uid == parse_public_uid(query.route_id))
    if include_status and query.status and query.status != InboxStatus.PARTIAL:
        conditions.append(KafkaMessageRoute.status == query.status)
    return conditions


def route_exists(conditions: list[ColumnElement[bool]]) -> ColumnElement[bool]:
    """将子条件关联至单份原文，不对消息行做展开连接。"""
    return exists(
        select(KafkaMessageRoute.id).where(
            KafkaMessageRoute.message_id == KafkaInbox.id, *conditions
        )
    )


@dataclass(frozen=True, kw_only=True)
class RouteSummary:
    """接受阶段汇总，不推断 Worker 的运行成功。"""

    total: int = 0
    accepted: int = 0
    rejected: int = 0
    pending: int = 0
    waiting: int = 0

    @property
    def status(self) -> InboxStatus:
        if self.pending:
            return InboxStatus.SUBMIT_RETRY_WAIT if self.waiting else InboxStatus.RECEIVED
        if self.total and self.accepted == self.total:
            return InboxStatus.ACCEPTED
        if self.total and self.rejected == self.total:
            return InboxStatus.REJECTED
        return InboxStatus.PARTIAL

    def apply(self, response: MessageResponse) -> MessageResponse:
        """仅新模式使用分支投影，历史单策略字段原样保留。"""
        if response.subscription_id is None or (
            not self.total and response.status == InboxStatus.IGNORED
        ):
            return response
        return response.model_copy(
            update={
                "status": self.status,
                "route_count": self.total,
                "accepted_routes": self.accepted,
                "rejected_routes": self.rejected,
                "pending_routes": self.pending,
            }
        )


async def route_summaries(session: AsyncSession, message_ids: list[int]) -> dict[int, RouteSummary]:
    """当前分页的分支一次聚合，避免逐行读取正文或运行。"""
    if not message_ids:
        return {}
    rows = (
        await session.execute(
            select(
                KafkaMessageRoute.message_id,
                func.count(),
                func.sum(case((KafkaMessageRoute.status == InboxStatus.ACCEPTED, 1), else_=0)),
                func.sum(case((KafkaMessageRoute.status == InboxStatus.REJECTED, 1), else_=0)),
                func.sum(
                    case(
                        (
                            KafkaMessageRoute.status.in_(
                                [InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                func.sum(
                    case((KafkaMessageRoute.status == InboxStatus.SUBMIT_RETRY_WAIT, 1), else_=0)
                ),
            )
            .where(KafkaMessageRoute.message_id.in_(message_ids))
            .group_by(KafkaMessageRoute.message_id)
        )
    ).all()
    return {
        identifier: RouteSummary(
            total=total,
            accepted=int(accepted),
            rejected=int(rejected),
            pending=int(pending),
            waiting=int(waiting),
        )
        for identifier, total, accepted, rejected, pending, waiting in rows
    }


def partial_condition(query: MessageQuery, tenant_id: str) -> ColumnElement[bool]:
    """部分接受只在所选范围已无积压且同时有接受/拒绝分支时成立。"""
    scope = route_conditions(query, tenant_id, include_status=False)
    return and_(
        route_exists([*scope, KafkaMessageRoute.status == InboxStatus.ACCEPTED]),
        route_exists([*scope, KafkaMessageRoute.status == InboxStatus.REJECTED]),
        ~route_exists(
            [
                *scope,
                KafkaMessageRoute.status.in_([InboxStatus.RECEIVED, InboxStatus.SUBMIT_RETRY_WAIT]),
            ]
        ),
    )
