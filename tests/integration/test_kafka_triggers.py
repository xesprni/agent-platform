"""真实 MySQL 验证显式 Topic 路由、单份原文、多策略恢复和配置并发边界。"""

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria

from agent_platform.adapters.kafka.models import InboxStatus
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.constants import AuthorizationMode
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, LoginCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.kafka_triggers.contracts import (
    IngressStatus,
    InitializePositionsCommand,
    InitialPosition,
    ReceiveKafkaCommand,
)
from agent_platform.modules.kafka_triggers.ingress import KafkaIngressService
from agent_platform.modules.kafka_triggers.models import (
    KafkaMessageRoute,
    KafkaTopicSubscription,
)
from agent_platform.modules.kafka_triggers.reader import KafkaRouteReader
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    KafkaTriggerQuery,
    SetKafkaTriggerEnabledCommand,
    UpdateKafkaSubscriptionCommand,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.modules.messages.contracts import InputRecord, MessageAction
from agent_platform.modules.messages.operations import MessageOperations
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import (
    MessageOperationCommand,
    MessageQuery,
    MessageReplayCommand,
    MessageReprocessCommand,
)
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import CompleteRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def published_policy(database: Database, settings: Settings, actor: Actor) -> Policy:
    """通过受管理审核入口创建独立已发布策略，不伪造发布指针。"""
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="触发器策略", scenario=new_id()), actor
        )
        candidate = await rules.create(
            policy.uid,
            CreateChangeCommand(
                bundle={
                    "schema_version": 2,
                    "graph": {
                        "nodes": [
                            {
                                "id": "result",
                                "kind": "output",
                                "bindings": {"score": "request.score"},
                            }
                        ],
                        "edges": [],
                    },
                }
            ),
            actor,
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(candidate.uid, revision, actor)
        await rules.submit_review(candidate.uid, revision, actor)
        await rules.approve(candidate.uid, revision, actor)
        await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
        return policy


@pytest.fixture
async def trigger_context():
    """每例隔离随机租户；全局扫描只附加本例 Session criteria，保留真实 LIMIT/锁语义。"""
    settings = Settings(bootstrap_tenant_id=f"trigger-{new_id()}")
    database = Database(settings)
    identity = Identity(
        uid=new_id(),
        tenant_id=settings.bootstrap_tenant_id,
        username="trigger-admin",
        permissions=[],
        authz_mode=AuthorizationMode.SIMPLE,
        is_admin=False,
        kind="human",
        enabled=True,
    )
    async with database.sessions.begin() as session:
        session.add(identity)
        await session.flush()
    actor = IdentityService.actor(identity)

    class ScopedSession(Session):
        """限制本测试的后台扫描，不修改其他验收租户。"""

    def scope_query(execution):
        if execution.is_select:
            execution.statement = execution.statement.options(
                with_loader_criteria(
                    KafkaMessageRoute, KafkaMessageRoute.tenant_id == actor.tenant_id
                ),
                with_loader_criteria(
                    KafkaTopicSubscription, KafkaTopicSubscription.tenant_id == actor.tenant_id
                ),
            )

    event.listen(ScopedSession, "do_orm_execute", scope_query)
    database.sessions = async_sessionmaker(
        database.engine,
        class_=AsyncSession,
        sync_session_class=ScopedSession,
        expire_on_commit=False,
    )
    async with database.sessions.begin() as session:
        stored_identity = await session.get(Identity, actor.internal_id)
        stored_identity.password_hash = IdentityService(session, settings).passwords.hash(
            "trigger-validation-password"
        )
    async with database.sessions() as session:
        connection = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name="触发器来源",
                kind="kafka",
                config=ConnectionConfig(kafka_bootstrap_servers=["127.0.0.1:29092"]),
            ),
            actor,
        )
        key = await IdentityService(session, settings).login(
            LoginCommand(
                username=actor.username,
                password="trigger-validation-password",
                tenant_id=actor.tenant_id,
            )
        )
    first = await published_policy(database, settings, actor)
    second = await published_policy(database, settings, actor)
    yield database, settings, actor, connection["id"], first, second, key["access_token"]
    event.remove(ScopedSession, "do_orm_execute", scope_query)
    await database.close()


def trigger_command(
    connection_id: str,
    policy_id: str,
    *,
    enabled: bool = True,
    initial_position: InitialPosition | None = InitialPosition.EARLIEST,
) -> CreateKafkaTriggerCommand:
    """相同 Topic 绑定不同策略，消费起点只在首次订阅使用。"""
    return CreateKafkaTriggerCommand(
        name="Kafka 策略触发",
        connection_id=connection_id,
        connection_revision=1,
        topic="configured-topic",
        policy_id=policy_id,
        initial_position=initial_position,
        enabled=enabled,
    )


def record(
    offset: int = 0,
    *,
    value: bytes | None = None,
    topic: str = "configured-topic",
    request_id: str | None = None,
) -> InputRecord:
    """正文场景故意不匹配任何真实策略，证明它不能拥有路由权。"""
    payload = (
        value
        if value is not None
        else json.dumps(
            {
                "business_id": "order-1",
                "request_id": request_id or new_id(),
                "scenario": "untrusted-other-policy",
                "subject_id": "customer",
                "event_time": datetime.now(UTC).isoformat(),
                "data": {"score": 9},
            }
        ).encode()
    )
    return InputRecord(
        topic=topic,
        partition=0,
        offset=offset,
        value=payload,
        key=b"key\xff",
        headers=(("tag", b"a"), ("tag", b""), ("null", None)),
        timestamp=1700000000000,
    )


async def capture(
    database: Database, settings: Settings, subscription_id: str, original: InputRecord
):
    return await KafkaIngressService(database, settings).receive(
        ReceiveKafkaCommand(subscription_id=subscription_id, expected_revision=1, record=original)
    )


async def test_only_enabled_matching_topic_is_stored(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(
        trigger_command(connection_id, first.uid, enabled=False), actor
    )
    assert (
        await capture(database, settings, configured.subscription_id, record())
    ).status == IngressStatus.NO_ROUTE
    configured = await triggers.set_enabled(
        configured.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=True), actor
    )
    assert (
        await capture(
            database, settings, configured.subscription_id, record(topic="unconfigured-topic")
        )
    ).status == IngressStatus.NO_ROUTE
    assert (await MessageReader(database).list(MessageQuery(), actor)).total == 0
    receipt = await capture(database, settings, configured.subscription_id, record())
    assert receipt.status == IngressStatus.STORED and receipt.route_count == 1
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 0
        )
    assert await KafkaRouteService(database, settings).tick() == 1
    assert (
        await MessageReader(database).get(receipt.message_id, actor)
    ).status == InboxStatus.ACCEPTED


async def test_single_payload_fanout_dedup_and_frozen_membership(trigger_context):
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    first_trigger = await triggers.create(trigger_command(connection_id, first.uid), actor)
    second_trigger = await triggers.create(trigger_command(connection_id, second.uid), actor)
    original = record()
    receipts = await asyncio.gather(
        capture(database, settings, first_trigger.subscription_id, original),
        capture(database, settings, first_trigger.subscription_id, original),
    )
    assert receipts[0] == receipts[1] and receipts[0].route_count == 2
    message_id = receipts[0].message_id
    reader = MessageReader(database)
    assert (await reader.list(MessageQuery(), actor)).total == 1
    stats = await reader.statistics(MessageQuery(), actor)
    assert stats.total_messages == 1 and stats.total_routes == 2 and stats.pending_routes == 2
    assert stats.stored_bytes == original.payload_size + original.metadata_size
    assert (await reader.payload(message_id, actor)).headers[0].key == "tag"
    assert await KafkaRouteService(database, settings).tick() == 2
    routes = (await KafkaRouteReader(database).list(message_id, MessageQuery(), actor)).items
    assert {route.policy_id for route in routes} == {first.uid, second.uid}
    assert len({route.run_id for route in routes}) == 2
    assert all(route.status == InboxStatus.ACCEPTED for route in routes)
    for route in routes:
        run = await RunService(database, settings).get(route.run_id, actor)
        assert (
            run.scenario == route.scenario
            and run.policy_id == (first.id if route.policy_id == first.uid else second.id)
            and run.business_id == "order-1"
        )
        assert (await reader.list(MessageQuery(), actor, run_id=run.uid)).total == 1
    third = await published_policy(database, settings, actor)
    await triggers.create(trigger_command(connection_id, third.uid), actor)
    await triggers.update(
        first_trigger.id, UpdateKafkaTriggerCommand(expected_revision=1, name="新名称"), actor
    )
    repeated = await capture(database, settings, first_trigger.subscription_id, original)
    assert repeated.route_count == 2
    assert (
        await KafkaRouteReader(database).list(
            message_id, MessageQuery(trigger_id=first_trigger.id), actor
        )
    ).items[0].trigger_name == first_trigger.name
    assert (
        await capture(database, settings, first_trigger.subscription_id, record(1))
    ).route_count == 3
    assert second_trigger.subscription_id == first_trigger.subscription_id


async def test_one_policy_wait_does_not_block_other_and_retry_is_scoped(
    trigger_context, monkeypatch
):
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    await triggers.create(trigger_command(connection_id, second.uid), actor)
    receipt = await capture(database, settings, configured.subscription_id, record())
    original_accept = RunService.accept_kafka_evaluation

    async def temporarily_unavailable(self, session, command, accepting_actor, **kwargs):
        if command.scenario == first.scenario:
            raise DomainError("POLICY_NOT_PUBLISHED", "测试暂时不可用", 409)
        return await original_accept(self, session, command, accepting_actor, **kwargs)

    monkeypatch.setattr(RunService, "accept_kafka_evaluation", temporarily_unavailable)
    assert await KafkaRouteService(database, settings).tick() == 2
    reader = MessageReader(database)
    routes = (
        await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
    ).items
    failed = next(route for route in routes if route.policy_id == first.uid)
    succeeded = next(route for route in routes if route.policy_id == second.uid)
    assert (
        failed.status == InboxStatus.SUBMIT_RETRY_WAIT and succeeded.status == InboxStatus.ACCEPTED
    )
    assert (
        await reader.list(
            MessageQuery(policy_id=second.uid, status=InboxStatus.SUBMIT_RETRY_WAIT), actor
        )
    ).total == 0
    assert (await reader.statistics(MessageQuery(policy_id=first.uid), actor)).pending_routes == 1
    monkeypatch.setattr(RunService, "accept_kafka_evaluation", original_accept)
    operation = await MessageOperations(database, settings).execute(
        receipt.message_id,
        MessageOperationCommand(idempotency_key="retry-one"),
        actor,
        action=MessageAction.RETRY,
        route_id=failed.id,
    )
    repeated = await MessageOperations(database, settings).execute(
        receipt.message_id,
        MessageOperationCommand(idempotency_key="retry-one"),
        actor,
        action=MessageAction.RETRY,
        route_id=failed.id,
    )
    assert operation.id == repeated.id and operation.route_id == failed.id
    assert operation.status == "ACCEPTED"
    after = (await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)).items
    assert next(route for route in after if route.id == succeeded.id).run_id == succeeded.run_id
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 2
        )
    with pytest.raises(DomainError, match="策略"):
        await MessageOperations(database, settings).execute(
            receipt.message_id,
            MessageOperationCommand(idempotency_key="whole"),
            actor,
            action=MessageAction.RETRY,
        )
    with pytest.raises(DomainError, match="分支"):
        await KafkaMessageService(database, settings).process(receipt.message_id, actor)


async def test_source_conflict_and_receive_transaction_rollback(trigger_context, monkeypatch):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    configured = await KafkaTriggerService(database, settings).create(
        trigger_command(connection_id, first.uid), actor
    )
    from agent_platform.modules.kafka_triggers import ingress

    real_audit = ingress.record_audit

    def fail_after_payload(*args, **kwargs):
        raise RuntimeError("接收提交前退出")

    monkeypatch.setattr(ingress, "record_audit", fail_after_payload)
    original = record()
    with pytest.raises(RuntimeError, match="接收提交前"):
        await capture(database, settings, configured.subscription_id, original)
    assert (await MessageReader(database).list(MessageQuery(), actor)).total == 0
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(KafkaMessageRoute)) == 0
    monkeypatch.setattr(ingress, "record_audit", real_audit)
    receipt = await capture(database, settings, configured.subscription_id, original)
    with pytest.raises(DomainError) as conflict:
        await capture(database, settings, configured.subscription_id, record(value=b"different"))
    assert conflict.value.code == "KAFKA_SOURCE_CONFLICT"
    assert (await MessageReader(database).list(MessageQuery(), actor)).items[
        0
    ].id == receipt.message_id


async def test_initial_positions_are_fixed_and_revision_and_generation_fenced(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    with pytest.raises(DomainError) as missing:
        await triggers.create(
            trigger_command(connection_id, first.uid, initial_position=None), actor
        )
    assert missing.value.code == "KAFKA_INITIAL_POSITION_REQUIRED"
    configured = await triggers.create(
        trigger_command(connection_id, first.uid, initial_position=InitialPosition.LATEST), actor
    )
    subscriptions = KafkaSubscriptionService(database, settings)
    position = InitializePositionsCommand(
        subscription_id=configured.subscription_id, expected_revision=1, positions={0: 10}
    )
    assert await subscriptions.initialize_positions(position) == {0: 10}
    assert await subscriptions.initialize_positions(
        InitializePositionsCommand(
            subscription_id=configured.subscription_id,
            expected_revision=1,
            positions={0: 20, 1: 30},
        )
    ) == {0: 10, 1: 30}
    runtime = await subscriptions.runtime(configured.subscription_id)
    assert dict(runtime.partition_offsets) == {0: 10, 1: 30}
    assert runtime.initial_position == InitialPosition.LATEST
    with pytest.raises(TypeError):
        runtime.partition_offsets[0] = 99
    assert (
        await KafkaIngressService(database, settings).receive(
            ReceiveKafkaCommand(
                subscription_id=configured.subscription_id,
                expected_revision=1,
                expected_credential_generation=runtime.credential_generation + 1,
                record=record(),
            )
        )
    ).status == IngressStatus.NO_ROUTE
    with pytest.raises(DomainError) as stale:
        await subscriptions.initialize_positions(
            InitializePositionsCommand(
                subscription_id=configured.subscription_id, expected_revision=2, positions={2: 40}
            )
        )
    assert stale.value.code == "REVISION_CONFLICT"
    with pytest.raises(DomainError):
        await subscriptions.initialize_positions(
            InitializePositionsCommand(
                subscription_id=configured.subscription_id, expected_revision=1, positions={2: -1}
            )
        )


async def test_trigger_cas_duplicate_and_cross_tenant_boundaries(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    with pytest.raises(DomainError) as duplicate:
        await triggers.create(trigger_command(connection_id, first.uid), actor)
    assert duplicate.value.code == "KAFKA_TRIGGER_CONFLICT"
    configured = await triggers.set_enabled(
        configured.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=False), actor
    )
    assert configured.revision == 2
    with pytest.raises(DomainError) as stale:
        await triggers.set_enabled(
            configured.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=True), actor
        )
    assert stale.value.code == "REVISION_CONFLICT"
    revisions = await triggers.revisions(configured.id, KafkaTriggerQuery(), actor)
    assert [row.revision for row in revisions.items] == [2, 1]
    assert revisions.items[1].definition["enabled"] is True
    other = actor.model_copy(update={"tenant_id": "other-tenant"})
    with pytest.raises(DomainError):
        await triggers.get(configured.id, other)
    with pytest.raises(DomainError):
        await triggers.create(trigger_command(connection_id, first.uid), other)


async def test_connection_disable_and_identity_revoke_do_not_use_cached_runtime(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    configured = await KafkaTriggerService(database, settings).create(
        trigger_command(connection_id, first.uid), actor
    )
    runtime = await KafkaSubscriptionService(database, settings).runtime(configured.subscription_id)
    assert runtime is not None
    async with database.sessions.begin() as session:
        await session.execute(
            update(Connection).where(Connection.uid == connection_id).values(enabled=False)
        )
    assert (
        await capture(database, settings, configured.subscription_id, record())
    ).status == IngressStatus.NO_ROUTE
    assert (await MessageReader(database).list(MessageQuery(), actor)).total == 0
    async with database.sessions.begin() as session:
        await session.execute(
            update(Connection).where(Connection.uid == connection_id).values(enabled=True)
        )
    receipt = await capture(database, settings, configured.subscription_id, record())
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.uid == configured.service_identity_id)
            .values(enabled=False)
        )
    await KafkaRouteService(database, settings).tick()
    routes = await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
    async with database.sessions() as session:
        audit_identity = await session.scalar(
            select(Identity.uid)
            .join(AuditRecord, AuditRecord.actor_id == Identity.id)
            .where(
                AuditRecord.tenant_id == actor.tenant_id,
                AuditRecord.action == "kafka.route.identity_rejected",
                AuditRecord.resource_id == routes.items[0].id,
            )
        )
        assert audit_identity == configured.service_identity_id
    assert (
        routes.items[0].status == InboxStatus.REJECTED
        and routes.items[0].error_code == "KAFKA_IDENTITY_DISABLED"
    )
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 0
        )


async def test_record_before_pause_continues_but_pause_wins_next_receive(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    original = record()
    receipt = await capture(database, settings, configured.subscription_id, original)
    await triggers.set_enabled(
        configured.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=False), actor
    )
    assert (
        await capture(database, settings, configured.subscription_id, original)
    ).status == IngressStatus.STORED
    assert (
        await capture(database, settings, configured.subscription_id, record(1))
    ).status == IngressStatus.NO_ROUTE
    await KafkaRouteService(database, settings).tick()
    assert (
        await MessageReader(database).get(receipt.message_id, actor)
    ).status == InboxStatus.ACCEPTED


@pytest.mark.parametrize("payload", [b"not-json", b'{"score":NaN}', b'"bad"', b"", b"null"])
async def test_invalid_input_is_saved_only_after_match_and_rejected_per_route(
    trigger_context, payload
):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    configured = await KafkaTriggerService(database, settings).create(
        trigger_command(connection_id, first.uid), actor
    )
    receipt = await capture(database, settings, configured.subscription_id, record(value=payload))
    await KafkaRouteService(database, settings).tick()
    result = await MessageReader(database).get(receipt.message_id, actor)
    assert result.status == InboxStatus.REJECTED and result.rejected_routes == 1
    assert (
        await MessageReader(database).payload(receipt.message_id, actor)
    ).value_base64 is not None
    assert (await MessageReader(database).statistics(MessageQuery(), actor)).stored_bytes >= len(
        payload
    )


async def test_route_reprocess_replay_and_cross_branch_reference_rejection(trigger_context):
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    await triggers.create(trigger_command(connection_id, second.uid), actor)
    receipt = await capture(database, settings, configured.subscription_id, record())
    await KafkaRouteService(database, settings).tick()
    routes = (
        await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
    ).items
    source, other = routes
    runs = RunService(database, settings)
    claim = await runs.claim(source.run_id)
    await runs.complete(
        claim, CompleteRunCommand(result={"score": 9}, trace=[], bundle_digest=claim.bundle_digest)
    )
    operations = MessageOperations(database, settings)
    rejected = await operations.execute(
        receipt.message_id,
        MessageReplayCommand(idempotency_key="wrong-branch", source_run_id=other.run_id),
        actor,
        action=MessageAction.REPLAY,
        route_id=source.id,
    )
    assert rejected.status == "FAILED" and rejected.error_code == "MESSAGE_RUN_MISMATCH"
    replay = await operations.execute(
        receipt.message_id,
        MessageReplayCommand(idempotency_key="own-replay"),
        actor,
        action=MessageAction.REPLAY,
        route_id=source.id,
    )
    assert replay.status == "ACCEPTED" and replay.source_run_id == source.run_id
    reprocessed = await operations.execute(
        receipt.message_id,
        MessageReprocessCommand(idempotency_key="own-reprocess"),
        actor,
        action=MessageAction.REPROCESS,
        route_id=source.id,
    )
    assert reprocessed.status == "ACCEPTED"
    assert (await runs.get(reprocessed.run_id, actor)).policy_id == (
        first.id if source.policy_id == first.uid else second.id
    )
    assert (
        await KafkaRouteReader(database).list(
            receipt.message_id, MessageQuery(route_id=other.id), actor
        )
    ).items[0].run_id == other.run_id
    filtered = await MessageReader(database).operations(
        receipt.message_id, MessageQuery(route_id=source.id), actor
    )
    assert filtered.total >= 3 and all(op.route_id == source.id for op in filtered.items)


async def test_http_permissions_and_filtered_totals(trigger_context):
    database, settings, actor, connection_id, first, second, _ = trigger_context
    http_actor = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="trigger-http-human",
            kind="human",
            permissions=actor.permissions - {Permission.REVIEW},
        ),
    )
    from runtime_fixtures import human_access_token
    token = await human_access_token(database, settings, http_actor)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            response = await client.post(
                "/admin/riskcenter/kafka/triggers",
                json=trigger_command(connection_id, first.uid).model_dump(mode="json"),
            )
            assert response.status_code == 200, response.text
            configured = response.json()
            response = await client.post(
                "/admin/riskcenter/kafka/triggers",
                json=trigger_command(connection_id, second.uid).model_dump(mode="json"),
            )
            assert response.status_code == 200
            receipt = await capture(database, settings, configured["subscription_id"], record())
            await KafkaRouteService(database, settings).tick()
            response = await client.get(
                "/admin/riskcenter/kafka/messages", params={"policy_id": first.uid, "limit": 1}
            )
            assert response.status_code == 200 and response.json()["total"] == 1
            assert response.json()["items"][0]["route_count"] == 2
            routes = await client.get(f"/admin/riskcenter/kafka/messages/{receipt.message_id}/routes")
            assert routes.json()["total"] == 2
            wrong = await client.post(
                f"/admin/riskcenter/kafka/messages/{receipt.message_id}/routes/{new_id()}/retry",
                json={"idempotency_key": "bad"},
            )
            assert wrong.status_code == 404
            async with database.sessions.begin() as session:
                await session.execute(
                    update(Identity)
                    .where(Identity.id == http_actor.internal_id)
                    .values(permissions=[Permission.READ])
                )
            denied = await client.post(
                f"/admin/riskcenter/kafka/triggers/{configured['id']}/enabled",
                json={"expected_revision": 1, "enabled": False},
            )
            # 当前人工能力由身份类型固定，历史权限JSON不再模拟只读或撤权。
            assert denied.status_code == 200
            assert (await client.get(f"/admin/riskcenter/kafka/messages/{receipt.message_id}/payload")).status_code == 200
            async with database.sessions.begin() as session:
                await session.execute(update(Identity).where(Identity.id == http_actor.internal_id).values(enabled=False))
            assert (await client.get("/admin/riskcenter/kafka/triggers")).status_code == 401
            assert (await client.get(f"/admin/riskcenter/kafka/messages/{receipt.message_id}/payload")).status_code == 401


async def test_partial_summary_exhaustion_and_manual_retry_keep_other_branch(
    trigger_context, monkeypatch
):
    """永久预算耗尽和其他策略接受形成 PARTIAL，消息体积不随分支翻倍。"""
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    await triggers.create(trigger_command(connection_id, second.uid), actor)
    receipt = await capture(database, settings, configured.subscription_id, record())
    accept = RunService.accept_kafka_evaluation

    async def fail_one(self, session, command, accepting_actor, **kwargs):
        if command.scenario == first.scenario:
            raise DomainError("POLICY_NOT_PUBLISHED", "测试暂时不可用", 409)
        return await accept(self, session, command, accepting_actor, **kwargs)

    monkeypatch.setattr(RunService, "accept_kafka_evaluation", fail_one)
    await KafkaRouteService(database, settings).tick()
    routes = (
        await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
    ).items
    failed = next(item for item in routes if item.policy_id == first.uid)
    other = next(item for item in routes if item.policy_id == second.uid)
    async with database.sessions.begin() as session:
        await session.execute(
            update(KafkaMessageRoute)
            .where(KafkaMessageRoute.uid == failed.id)
            .values(next_attempt_at=None)
        )
    await KafkaRouteService(
        database, settings.model_copy(update={"kafka_message_submit_max_attempts": 1})
    ).process(failed.id, actor.tenant_id)
    reader = MessageReader(database)
    assert (await reader.get(receipt.message_id, actor)).status == InboxStatus.PARTIAL
    assert (await reader.list(MessageQuery(status=InboxStatus.PARTIAL), actor)).total == 1
    assert (
        await reader.list(MessageQuery(policy_id=first.uid, status=InboxStatus.ACCEPTED), actor)
    ).total == 0
    stats = await reader.statistics(MessageQuery(), actor)
    assert (
        stats.total_messages == 1 and stats.rejected_messages == 1 and stats.pending_messages == 0
    )
    assert stats.total_routes == 2 and stats.rejected_routes == 1
    monkeypatch.setattr(RunService, "accept_kafka_evaluation", accept)
    result = await MessageOperations(database, settings).execute(
        receipt.message_id,
        MessageOperationCommand(idempotency_key="after-budget"),
        actor,
        action=MessageAction.RETRY,
        route_id=failed.id,
    )
    assert result.status == "ACCEPTED"
    final = (
        await KafkaRouteReader(database).list(
            receipt.message_id, MessageQuery(route_id=other.id), actor
        )
    ).items[0]
    assert final.run_id == other.run_id


async def test_empty_filtered_subscription_page_keeps_cursor(trigger_context):
    """源状态失效整页仍有扫描游标，不能饿死后续有效来源。"""
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    await triggers.create(trigger_command(connection_id, first.uid), actor)
    await triggers.create(
        trigger_command(connection_id, second.uid).model_copy(update={"topic": "another-topic"}),
        actor,
    )
    async with database.sessions() as session:
        subscriptions = (
            await session.scalars(
                select(KafkaTopicSubscription).order_by(KafkaTopicSubscription.id)
            )
        ).all()
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == subscriptions[0].service_identity_id)
            .values(enabled=False)
        )
    service = KafkaSubscriptionService(database, settings)
    first_page = await service.list_enabled(limit=1)
    assert first_page.items == () and first_page.next_cursor == subscriptions[0].uid
    second_page = await service.list_enabled(after_id=first_page.next_cursor, limit=1)
    assert [row.id for row in second_page.items] == [subscriptions[1].uid]


async def test_receive_pause_real_lock_order_both_outcomes(trigger_context, monkeypatch):
    """在真实事务中设置门闩，验证接收先锁定和停用先锁定两种合法边界。"""
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    entered, release = asyncio.Event(), asyncio.Event()
    receive_locked = KafkaMessageService.receive_locked

    async def hold_capture(self, session, command, current_actor):
        entered.set()
        await release.wait()
        return await receive_locked(self, session, command, current_actor)

    monkeypatch.setattr(KafkaMessageService, "receive_locked", hold_capture)
    async with asyncio.timeout(5):
        receiving = asyncio.create_task(
            capture(database, settings, configured.subscription_id, record())
        )
        await entered.wait()
        pausing = asyncio.create_task(
            triggers.set_enabled(
                configured.id,
                SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=False),
                actor,
            )
        )
        await asyncio.sleep(0.02)
        assert not pausing.done()
        release.set()
        receipt = await receiving
        paused = await pausing
    assert receipt.status == IngressStatus.STORED
    monkeypatch.setattr(KafkaMessageService, "receive_locked", receive_locked)
    configured = await triggers.set_enabled(
        configured.id,
        SetKafkaTriggerEnabledCommand(expected_revision=paused.revision, enabled=True),
        actor,
    )
    entered, release = asyncio.Event(), asyncio.Event()
    save_revision = KafkaTriggerService._save_revision

    async def hold_pause(self, session, row, subscription, current_actor, action):
        entered.set()
        await release.wait()
        return await save_revision(self, session, row, subscription, current_actor, action)

    monkeypatch.setattr(KafkaTriggerService, "_save_revision", hold_pause)
    async with asyncio.timeout(5):
        pausing = asyncio.create_task(
            triggers.set_enabled(
                configured.id,
                SetKafkaTriggerEnabledCommand(expected_revision=configured.revision, enabled=False),
                actor,
            )
        )
        await entered.wait()
        receiving = asyncio.create_task(
            capture(database, settings, configured.subscription_id, record(1))
        )
        await asyncio.sleep(0.02)
        assert not receiving.done()
        release.set()
        await pausing
        receipt_after_pause = await receiving
    assert receipt_after_pause.status == IngressStatus.NO_ROUTE
    assert (await MessageReader(database).list(MessageQuery(), actor)).total == 1


async def test_trigger_target_edit_cannot_reassign_captured_message(trigger_context):
    """修改目标只影响新接入，待接受旧分支仍固定原策略与触发器修订。"""
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    before = await capture(database, settings, configured.subscription_id, record())
    changed = await triggers.update(
        configured.id, UpdateKafkaTriggerCommand(expected_revision=1, policy_id=second.uid), actor
    )
    after = await capture(database, settings, configured.subscription_id, record(1))
    assert changed.revision == 2
    await KafkaRouteService(database, settings).tick()
    reader = KafkaRouteReader(database)
    first_route = (await reader.list(before.message_id, MessageQuery(), actor)).items[0]
    second_route = (await reader.list(after.message_id, MessageQuery(), actor)).items[0]
    assert first_route.policy_id == first.uid and first_route.trigger_revision == 1
    assert second_route.policy_id == second.uid and second_route.trigger_revision == 2
    assert first_route.status == second_route.status == InboxStatus.ACCEPTED


async def test_different_offsets_with_same_request_share_policy_runs(trigger_context):
    """业务幂等可以共用运行，但每条物理消息及各策略证据都保留。"""
    database, settings, actor, connection_id, first, second, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    await triggers.create(trigger_command(connection_id, second.uid), actor)
    original = record()
    await capture(database, settings, configured.subscription_id, original)
    await capture(database, settings, configured.subscription_id, record(1, value=original.value))
    await KafkaRouteService(database, settings).tick()
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 2
        )
    reader = MessageReader(database)
    page = await reader.list(MessageQuery(policy_id=first.uid), actor)
    assert page.total == 2
    routes = (
        await KafkaRouteReader(database).list(
            page.items[0].id, MessageQuery(policy_id=first.uid), actor
        )
    ).items
    assert (await reader.list(MessageQuery(), actor, run_id=routes[0].run_id)).total == 2
    stats = await reader.statistics(MessageQuery(), actor)
    assert stats.total_messages == 2 and stats.total_routes == 4


async def test_subscription_revision_requires_pause_and_preserves_positions(trigger_context):
    """共享订阅变更不使老 consumer 或位置重置悄悄越过接收边界。"""
    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    configured = await triggers.create(trigger_command(connection_id, first.uid), actor)
    subscriptions = KafkaSubscriptionService(database, settings)
    await subscriptions.initialize_positions(
        InitializePositionsCommand(
            subscription_id=configured.subscription_id, expected_revision=1, positions={0: 123}
        )
    )
    with pytest.raises(DomainError) as busy:
        await subscriptions.update(
            configured.subscription_id,
            UpdateKafkaSubscriptionCommand(expected_revision=1, connection_revision=1),
            actor,
        )
    assert busy.value.code == "KAFKA_SUBSCRIPTION_BUSY"
    await triggers.set_enabled(
        configured.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=False), actor
    )
    changed = await subscriptions.update(
        configured.subscription_id,
        UpdateKafkaSubscriptionCommand(expected_revision=1, connection_revision=1),
        actor,
    )
    assert changed.revision == 2 and changed.initialized_partitions == 1
    assert (
        await capture(database, settings, configured.subscription_id, record())
    ).status == IngressStatus.NO_ROUTE
    async with database.sessions() as session:
        stored = await session.scalar(
            select(KafkaTopicSubscription).where(
                KafkaTopicSubscription.uid == configured.subscription_id
            )
        )
        assert stored.partition_offsets == {"0": 123}


async def test_public_uids_and_bounded_metadata_projection(trigger_context):
    """公开接口不泄漏数字键；页大小增长不能逐条读取关联或运行正文。"""
    from uuid import UUID

    database, settings, actor, connection_id, first, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    trigger = await triggers.create(trigger_command(connection_id, first.uid), actor)
    for offset in range(2):
        await capture(database, settings, trigger.subscription_id, record(offset))
    await KafkaRouteService(database, settings).tick()
    reader = MessageReader(database)
    statements: list[str] = []

    def record_query(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", record_query)
    try:
        single = await reader.list(MessageQuery(limit=1), actor)
        single_queries = len(statements)
        statements.clear()
        page = await reader.list(MessageQuery(limit=100), actor)
        assert len(page.items) == 2 and single.total == page.total == 2
        assert len(statements) == single_queries <= 6
        assert all(
            "raw_value" not in statement and "run.bundle" not in statement
            for statement in statements
        )
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", record_query)

    message = page.items[0]
    route = (await KafkaRouteReader(database).list(message.id, MessageQuery(), actor)).items[0]
    operation = await MessageOperations(database, settings).execute(
        message.id,
        MessageOperationCommand(idempotency_key=new_id()),
        actor,
        action=MessageAction.RETRY,
        route_id=route.id,
    )
    assert operation.actor_id == actor.id and operation.run_id == route.run_id
    for identifier in (
        trigger.id,
        trigger.subscription_id,
        trigger.connection_id,
        trigger.policy_id,
        trigger.service_identity_id,
        message.id,
        route.id,
        route.actor_id,
        route.run_id,
        operation.id,
        operation.message_id,
        operation.route_id,
        operation.actor_id,
    ):
        assert isinstance(identifier, str) and str(UUID(identifier)) == identifier
    assert (await reader.list(MessageQuery(policy_id="invalid"), actor)).total == 0
    assert (await reader.list(MessageQuery(trigger_id="invalid"), actor)).total == 0
    for call in (reader.get("invalid", actor), triggers.get("invalid", actor)):
        with pytest.raises(DomainError) as missing:
            await call
        assert missing.value.status_code == 404
