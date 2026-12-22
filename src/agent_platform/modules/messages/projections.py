"""消息公开投影：有界批量解析关联 UID，数字键只在服务端事务中使用。"""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.kafka.models import (
    KafkaInbox,
    KafkaMessageAttempt,
    KafkaMessageOperation,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.kafka_triggers.models import (
    KafkaMessageRoute,
    KafkaRouteAttempt,
    KafkaTopicSubscription,
)
from agent_platform.modules.messages.schemas import (
    MessageAttemptResponse,
    MessageOperationResponse,
    MessageResponse,
)
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEvidence
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run


async def message_views(session: AsyncSession, rows: Sequence[KafkaInbox]) -> list[MessageResponse]:
    """每页至多三次关联读取；旧消息缺策略时沿用固定运行归属。"""
    if not rows:
        return []
    tenants = {row.tenant_id for row in rows}
    runs = {
        row.id: row
        for row in (
            await session.execute(
                select(Run.id, Run.uid, Run.policy_id, Run.scenario).where(
                    Run.id.in_({item.run_id for item in rows if item.run_id is not None}),
                    Run.tenant_id.in_(tenants),
                )
            )
        ).all()
    }
    policy_ids = {
        item.policy_id or (runs[item.run_id].policy_id if item.run_id in runs else None)
        for item in rows
    }
    policies = {
        row.id: row
        for row in (
            await session.execute(
                select(Policy.id, Policy.uid, Policy.name).where(
                    Policy.id.in_({value for value in policy_ids if value is not None}),
                    Policy.tenant_id.in_(tenants),
                )
            )
        ).all()
    }
    subscriptions = {
        identifier: uid
        for identifier, uid in (
            await session.execute(
                select(KafkaTopicSubscription.id, KafkaTopicSubscription.uid).where(
                    KafkaTopicSubscription.id.in_(
                        {item.subscription_id for item in rows if item.subscription_id is not None}
                    )
                )
            )
        ).all()
    }
    result = []
    for row in rows:
        run = runs.get(row.run_id) if row.run_id is not None else None
        policy_id = row.policy_id or (run.policy_id if run else None)
        policy = policies.get(policy_id) if policy_id is not None else None
        result.append(
            MessageResponse(
                id=row.uid,
                source_id=row.source_id,
                topic=row.topic,
                partition=row.partition,
                offset=row.offset,
                payload_digest=row.payload_digest,
                status=row.status,
                run_id=run.uid if run else None,
                error_code=row.error_code,
                created_at=row.created_at,
                updated_at=row.updated_at,
                policy_id=policy.uid if policy else None,
                policy_name=policy.name if policy else None,
                scenario=row.scenario or (run.scenario if run else None),
                payload_size=row.payload_size,
                metadata_size=row.metadata_size,
                storage_status=row.storage_status,
                broker_timestamp=row.broker_timestamp,
                submit_attempts=row.submit_attempts,
                next_attempt_at=row.next_attempt_at,
                routing_mode=row.routing_mode,
                subscription_id=subscriptions.get(row.subscription_id),
            )
        )
    return result


async def operation_views(
    session: AsyncSession, rows: Sequence[KafkaMessageOperation]
) -> list[MessageOperationResponse]:
    """批量投影人工恢复记录，失败和重复请求也保留固定公开身份。"""
    if not rows:
        return []
    messages = {
        identifier: uid
        for identifier, uid in (
            await session.execute(
                select(KafkaInbox.id, KafkaInbox.uid).where(
                    KafkaInbox.id.in_({row.message_id for row in rows})
                )
            )
        ).all()
    }
    routes = {
        identifier: uid
        for identifier, uid in (
            await session.execute(
                select(KafkaMessageRoute.id, KafkaMessageRoute.uid).where(
                    KafkaMessageRoute.id.in_(
                        {row.route_id for row in rows if row.route_id is not None}
                    )
                )
            )
        ).all()
    }
    actors = {
        identifier: uid
        for identifier, uid in (
            await session.execute(
                select(Identity.id, Identity.uid).where(
                    Identity.id.in_({row.actor_id for row in rows})
                )
            )
        ).all()
    }
    run_ids = {
        value for row in rows for value in (row.run_id, row.source_run_id) if value is not None
    }
    runs = {
        identifier: uid
        for identifier, uid in (
            await session.execute(select(Run.id, Run.uid).where(Run.id.in_(run_ids)))
        ).all()
    }
    return [
        MessageOperationResponse(
            id=row.uid,
            message_id=messages[row.message_id],
            route_id=routes.get(row.route_id),
            action=row.action,
            status=row.status,
            run_id=runs.get(row.run_id),
            source_run_id=runs.get(row.source_run_id),
            actor_id=actors[row.actor_id],
            version_mode=row.version_mode,
            error_code=row.error_code,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def attempt_views(
    session: AsyncSession,
    rows: Sequence[KafkaMessageAttempt] | Sequence[KafkaRouteAttempt],
    *,
    include_input_evidence: bool = False,
) -> list[MessageAttemptResponse]:
    """尝试记录只批量解析真实执行身份，不泄露内部成员键。"""
    if not rows:
        return []
    actors = {
        identifier: uid
        for identifier, uid in (
            await session.execute(
                select(Identity.id, Identity.uid).where(
                    Identity.id.in_({row.actor_id for row in rows})
                )
            )
        ).all()
    }
    return [
        MessageAttemptResponse(
            id=row.uid,
            attempt=row.attempt,
            status=row.status,
            error_code=row.error_code,
            input_evidence=KafkaInputEvidence.model_validate(row.input_evidence)
            if include_input_evidence
            and isinstance(row, KafkaRouteAttempt)
            and row.input_evidence is not None
            else None,
            actor_id=actors[row.actor_id],
            created_at=row.created_at,
        )
        for row in rows
    ]
