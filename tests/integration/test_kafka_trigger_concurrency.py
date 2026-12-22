"""真实 MySQL 验证后台分支预读与人工恢复竞争后的锁内状态刷新。"""

import asyncio

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_kafka_triggers import capture, record, trigger_command
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox, KafkaMessageOperation
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaRouteAttempt
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.messages.contracts import MessageAction
from agent_platform.modules.messages.operations import MessageOperations
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import MessageOperationCommand
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("temporarily_unpublished", [False, True])
async def test_background_refreshes_route_after_manual_recovery(
    trigger_context, monkeypatch: pytest.MonkeyPatch, temporarily_unpublished: bool
) -> None:
    """后台已预读旧实体，人工抢先提交后必须采用新 run/次数/退避，不覆盖或再受理。"""
    database, settings, actor, connection_id, policy, _, _ = trigger_context
    trigger = await KafkaTriggerService(database, settings).create(
        trigger_command(connection_id, policy.uid), actor
    )
    receipt = await capture(database, settings, trigger.subscription_id, record())
    async with database.sessions() as session:
        route = await session.scalar(
            select(KafkaMessageRoute).where(
                KafkaMessageRoute.message_id.in_(
                    select(KafkaInbox.id).where(KafkaInbox.uid == receipt.message_id)
                )
            )
        )
        assert route is not None
        route_id = route.id
        route_uid = route.uid
    if temporarily_unpublished:
        async with database.sessions.begin() as session:
            await session.execute(
                update(Policy).where(Policy.id == policy.id).values(active_version=None)
            )

    background = KafkaRouteService(database, settings)
    initial_loaded = asyncio.Event()
    resume_background = asyncio.Event()
    original_lock = background.messages.lock

    async def pause_before_parent_lock(
        session: AsyncSession, message_id: str, context: Actor
    ) -> KafkaInbox:
        initial_loaded.set()
        await resume_background.wait()
        return await original_lock(session, message_id, context)

    monkeypatch.setattr(background.messages, "lock", pause_before_parent_lock)
    task = asyncio.create_task(background.process(route_id, actor.tenant_id))
    try:
        async with asyncio.timeout(5):
            await initial_loaded.wait()
        command = MessageOperationCommand(idempotency_key=new_id())
        operations = MessageOperations(database, settings)
        manual = await operations.execute(
            receipt.message_id, command, actor, action=MessageAction.RETRY, route_id=route_uid
        )
        resume_background.set()
        async with asyncio.timeout(5):
            await task

        repeated = await operations.execute(
            receipt.message_id, command, actor, action=MessageAction.RETRY, route_id=route_uid
        )
        assert repeated.id == manual.id and repeated.run_id == manual.run_id
        async with database.sessions() as session:
            current = await session.get(KafkaMessageRoute, route_id)
            attempts = list(
                await session.scalars(
                    select(KafkaRouteAttempt).where(KafkaRouteAttempt.route_id == route_id)
                )
            )
            run_count = await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            initial_count = await session.scalar(
                select(func.count())
                .select_from(KafkaMessageOperation)
                .where(
                    KafkaMessageOperation.route_id == route_id,
                    KafkaMessageOperation.action == MessageAction.INITIAL,
                )
            )
            assert current is not None and current.submit_attempts == 1
            assert current.actor_id == await session.scalar(
                select(Identity.id).where(Identity.uid == trigger.service_identity_id)
            )
            assert len(attempts) == 1 and attempts[0].actor_id == actor.internal_id
            if temporarily_unpublished:
                assert current.status == InboxStatus.SUBMIT_RETRY_WAIT
                assert current.next_attempt_at is not None
                assert current.run_id is None and run_count == 0 and initial_count == 0
            else:
                assert current.status == InboxStatus.ACCEPTED
                assert (
                    current.run_id
                    == await session.scalar(select(Run.id).where(Run.uid == manual.run_id))
                    and run_count == 1
                    and initial_count == 1
                )
        summary = await MessageReader(database).get(receipt.message_id, actor)
        assert summary.route_count == 1
        assert summary.pending_routes == int(temporarily_unpublished)
        assert summary.accepted_routes == int(not temporarily_unpublished)
    finally:
        resume_background.set()
        await asyncio.gather(task, return_exceptions=True)
