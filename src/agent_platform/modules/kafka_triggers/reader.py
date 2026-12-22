"""策略分支和接受尝试的只读投影，所有路径验证消息、分支与租户关系。"""

from sqlalchemy import func, select

from agent_platform.adapters.kafka.models import KafkaInbox
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.models import (
    KafkaMessageRoute,
    KafkaRouteAttempt,
    KafkaTrigger,
)
from agent_platform.modules.kafka_triggers.schemas import MessageRouteResponse
from agent_platform.modules.messages.projections import attempt_views
from agent_platform.modules.messages.schemas import (
    MessageAttemptResponse,
    MessagePage,
    MessageQuery,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError


class KafkaRouteReader:
    """摘要不加载原文；接受状态、策略版本与 Run 终态分别展示。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def list(
        self, message_id: str, query: MessageQuery, actor: Actor
    ) -> MessagePage[MessageRouteResponse]:
        """读取固定消息的分页策略记录，名称变化不改写触发器接受快照。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            message = await session.scalar(
                select(KafkaInbox.id).where(
                    KafkaInbox.uid == parse_public_uid(message_id),
                    KafkaInbox.tenant_id == actor.tenant_id,
                )
            )
            if message is None:
                raise DomainError("NOT_FOUND", "消息不存在", 404)
            conditions = [
                KafkaMessageRoute.message_id == message,
                KafkaMessageRoute.tenant_id == actor.tenant_id,
            ]
            if query.route_id:
                conditions.append(KafkaMessageRoute.uid == parse_public_uid(query.route_id))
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
            if query.status:
                conditions.append(KafkaMessageRoute.status == query.status)
            rows = (
                await session.execute(
                    select(
                        KafkaMessageRoute,
                        Policy.name,
                        Policy.uid,
                        KafkaTrigger.uid,
                        Identity.uid,
                        Run.uid,
                        Run.policy_version,
                        Run.status,
                    )
                    .join(KafkaTrigger, KafkaTrigger.id == KafkaMessageRoute.trigger_id)
                    .join(Identity, Identity.id == KafkaMessageRoute.actor_id)
                    .join(
                        Policy,
                        (Policy.id == KafkaMessageRoute.policy_id)
                        & (Policy.tenant_id == actor.tenant_id),
                    )
                    .outerjoin(
                        Run,
                        (Run.id == KafkaMessageRoute.run_id) & (Run.tenant_id == actor.tenant_id),
                    )
                    .where(*conditions)
                    .order_by(KafkaMessageRoute.created_at, KafkaMessageRoute.id)
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaMessageRoute).where(*conditions)
            )
            items = [
                MessageRouteResponse(
                    id=row.uid,
                    message_id=message_id,
                    trigger_id=trigger_uid,
                    trigger_name=row.trigger_name,
                    trigger_revision=row.trigger_revision,
                    policy_id=policy_uid,
                    policy_name=name,
                    scenario=row.scenario,
                    status=row.status,
                    run_id=run_uid,
                    error_code=row.error_code,
                    submit_attempts=row.submit_attempts,
                    next_attempt_at=row.next_attempt_at,
                    actor_id=actor_uid,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                    policy_version=version,
                    run_status=run_status,
                )
                for row, name, policy_uid, trigger_uid, actor_uid, run_uid, version, run_status in rows
            ]
            return MessagePage[MessageRouteResponse](items=items, total=total or 0)

    async def attempts(
        self, message_id: str, route_id: str, query: MessageQuery, actor: Actor
    ) -> MessagePage[MessageAttemptResponse]:
        """分支尝试独立编号；混用其他消息的分支 ID 返回不存在。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            route = await session.scalar(
                select(KafkaMessageRoute.id).where(
                    KafkaMessageRoute.uid == parse_public_uid(route_id),
                    KafkaMessageRoute.message_id.in_(
                        select(KafkaInbox.id).where(
                            KafkaInbox.uid == parse_public_uid(message_id),
                            KafkaInbox.tenant_id == actor.tenant_id,
                        )
                    ),
                    KafkaMessageRoute.tenant_id == actor.tenant_id,
                )
            )
            if route is None:
                raise DomainError("MESSAGE_ROUTE_NOT_FOUND", "消息策略记录不存在", 404)
            conditions = [
                KafkaRouteAttempt.route_id == route,
                KafkaRouteAttempt.message_id.in_(
                    select(KafkaInbox.id).where(KafkaInbox.uid == parse_public_uid(message_id))
                ),
                KafkaRouteAttempt.tenant_id == actor.tenant_id,
            ]
            rows = (
                await session.scalars(
                    select(KafkaRouteAttempt)
                    .where(*conditions)
                    .order_by(KafkaRouteAttempt.attempt.desc())
                    .limit(query.limit)
                    .offset(query.offset)
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(KafkaRouteAttempt).where(*conditions)
            )
            return MessagePage[MessageAttemptResponse](
                items=await attempt_views(session, rows, include_input_evidence=Permission.DATA_READ in actor.permissions), total=total or 0
            )
