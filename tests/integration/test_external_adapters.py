"""真实 MySQL、Kafka broker 与 HTTP MCP 协议验证，禁止以 mock 代替消息收发。"""

import asyncio
import json
import os
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import uvicorn
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria
from starlette.applications import Starlette
from starlette.routing import Mount

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_driver import KafkaConsumerDriver
from agent_platform.adapters.kafka.managed_registry import ManagedConsumerRegistry
from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox, KafkaOutbox, OutboxStatus
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.bootstrap.runtime import DatabaseCredentialResolver, Runtime
from agent_platform.entrypoints.kafka.bridge import KafkaBridge
from agent_platform.entrypoints.mcp.config import MCPSettings
from agent_platform.entrypoints.mcp.server import RuleMCPServer
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, CreateIdentityCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.kafka_triggers.contracts import InitialPosition, ReceiveKafkaCommand
from agent_platform.modules.kafka_triggers.ingress import KafkaIngressService
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaTopicSubscription
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    KafkaTriggerQuery,
    SetKafkaTriggerEnabledCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import MessageQuery
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import CompleteRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.json import canonical_json

pytestmark = pytest.mark.integration


@pytest.fixture
async def adapter_context():
    """独立租户和真实服务 API key；测试间不共用数据库连接池。"""
    settings = Settings().model_copy(update={"bootstrap_tenant_id": "adapter-" + new_id()})
    database = Database(settings)
    identity = Identity(
        uid=new_id(),
        tenant_id=settings.bootstrap_tenant_id,
        username="reviewer",
        permissions=sorted(Permission),
        kind="human",
        enabled=True,
    )
    async with database.sessions.begin() as session:
        session.add(identity)
        await session.flush()
    admin = Actor(
        id=identity.uid,
        internal_id=identity.id,
        tenant_id=identity.tenant_id,
        username=identity.username,
        permissions=frozenset(identity.permissions),
    )

    class ScopedSession(Session):
        """后台订阅和分支扫描保留真实 ORM，但只访问本例随机租户。"""

    def scope_query(execution):
        if execution.is_select:
            execution.statement = execution.statement.options(
                with_loader_criteria(
                    KafkaTopicSubscription, KafkaTopicSubscription.tenant_id == admin.tenant_id
                ),
                with_loader_criteria(
                    KafkaMessageRoute, KafkaMessageRoute.tenant_id == admin.tenant_id
                ),
            )

    event.listen(ScopedSession, "do_orm_execute", scope_query)
    database.sessions = async_sessionmaker(
        database.engine,
        class_=AsyncSession,
        sync_session_class=ScopedSession,
        expire_on_commit=False,
    )
    async with database.sessions() as session:
        identities = IdentityService(session, settings)
        service = await identities.create(
            CreateIdentityCommand(
                username="adapter-service",
                kind="service",
                permissions={
                    Permission.READ,
                    Permission.EDIT,
                    Permission.EXECUTE,
                    Permission.PUBLISH,
                },
            ),
            admin,
        )
        key = await identities.issue_key(service.id, admin)
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="协议测试", scenario=new_id()), admin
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
            admin,
        )
        change_id = candidate.uid
        revision = RevisionCommand(expected_revision=1)
        await rules.check(change_id, revision, admin)
        await rules.submit_review(change_id, revision, admin)
        await rules.approve(change_id, revision, admin)
        await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), admin)
    try:
        yield database, settings, admin, service, key["api_key"], policy, change_id
    finally:
        try:
            # 只停用本例随机租户的配置，保留台账和运行；不让已删除测试 Topic 留下活动消费者。
            triggers = KafkaTriggerService(database, settings)
            page = await triggers.list(KafkaTriggerQuery(limit=100), admin)
            for trigger in page.items:
                if trigger.enabled:
                    await triggers.set_enabled(
                        trigger.id,
                        SetKafkaTriggerEnabledCommand(
                            expected_revision=trigger.revision, enabled=False
                        ),
                        admin,
                    )
        finally:
            event.remove(ScopedSession, "do_orm_execute", scope_query)
            await database.close()


@pytest.mark.skipif(
    not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="显式配置真实测试 Kafka broker"
)
async def test_kafka_offsets_idempotency_and_result_redelivery(adapter_context):
    database, settings, admin_actor, actor, _, policy, _ = adapter_context
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    suffix = new_id()
    input_topic, output_topic = "test-input-" + suffix, "test-output-" + suffix
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    await admin.start()
    await admin.create_topics([NewTopic(input_topic, 1, 1), NewTopic(output_topic, 1, 1)])
    async with database.sessions() as session:
        connection = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name="Kafka接入-" + suffix,
                kind="kafka",
                config=ConnectionConfig(kafka_bootstrap_servers=brokers),
            ),
            admin_actor,
        )
    trigger = await KafkaTriggerService(database, settings).create(
        CreateKafkaTriggerCommand(
            name="协议触发器",
            connection_id=connection["id"],
            connection_revision=1,
            topic=input_topic,
            policy_id=policy.uid,
            initial_position=InitialPosition.EARLIEST,
        ),
        admin_actor,
    )
    async with database.sessions() as session:
        key = await IdentityService(session, settings).issue_key(
            trigger.service_identity_id, admin_actor
        )
    config = KafkaSettings(
        enabled=True,
        bootstrap_servers=brokers,
        source_id=suffix,
        output_topic=output_topic,
        service_token=SecretStr(key["api_key"]),
        batch_size=10,
        poll_timeout_ms=200,
    )
    bridge = KafkaBridge(database, settings, config)
    subscriptions = KafkaSubscriptionService(database, settings)
    ingress = KafkaIngressService(database, settings)
    options = ManagedKafkaSettings(_env_file=None, batch_size=10, poll_timeout_ms=200)

    def make_registry():
        return ManagedConsumerRegistry(
            catalog=subscriptions,
            ingress=ingress,
            credentials=DatabaseCredentialResolver(database, settings),
            options=options,
            allowed_hosts=settings.outbound_host_allowlist,
        )

    registry = make_registry()
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    output = AIOKafkaConsumer(
        output_topic,
        bootstrap_servers=brokers,
        group_id="test-verify-" + suffix,
        auto_offset_reset="earliest",
        enable_auto_commit=False,
    )
    try:
        await bridge.start()
        await registry.reconcile_once()
        await producer.start()
        await output.start()
        payload = {
            "business_id": "validation-business",
            "request_id": new_id(),
            "scenario": policy.scenario,
            "subject_id": "customer",
            "event_time": datetime.now(UTC).isoformat(),
            "data": {"score": 9},
        }
        first = await producer.send_and_wait(input_topic, canonical_json(payload).encode())
        await producer.send_and_wait(input_topic, canonical_json(payload).encode())
        await producer.send_and_wait(
            input_topic, canonical_json({**payload, "tenant_id": "forged"}).encode()
        )
        # 完整原文和分支已提交，故意在 broker offset 确认之前退出。
        managed_session = registry.entries[trigger.subscription_id].session
        driver = managed_session.driver
        assert isinstance(driver, KafkaConsumerDriver)
        async with asyncio.timeout(15):
            fetched = await driver.consumer.getone()
        runtime = await subscriptions.runtime(trigger.subscription_id)
        assert runtime is not None
        await ingress.receive(
            ReceiveKafkaCommand(
                subscription_id=runtime.id,
                expected_revision=runtime.revision,
                expected_credential_generation=runtime.credential_generation,
                record=InputRecord(
                    topic=fetched.topic,
                    partition=fetched.partition,
                    offset=fetched.offset,
                    value=fetched.value,
                    key=fetched.key,
                    headers=tuple(fetched.headers),
                    timestamp=fetched.timestamp,
                ),
            )
        )
        assert await driver.consumer.committed(TopicPartition(input_topic, first.partition)) is None
        await registry.close()
        registry = make_registry()
        await registry.reconcile_once()
        count = 0
        async with asyncio.timeout(20):
            while count < 3:
                count += await registry.poll_once()
        driver = registry.entries[trigger.subscription_id].session.driver
        assert isinstance(driver, KafkaConsumerDriver)
        assert await driver.consumer.committed(TopicPartition(input_topic, first.partition)) == 3
        # offset 已确认时策略尚未接受；恢复不依赖 broker 重发。
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
                )
                == 0
            )
        async with database.sessions() as session:
            route_ids = (
                await session.scalars(
                    select(KafkaMessageRoute.id).where(
                        KafkaMessageRoute.tenant_id == actor.tenant_id
                    )
                )
            ).all()
        for route_id in route_ids:
            await KafkaRouteService(database, settings).process(route_id, actor.tenant_id)
        async with database.sessions() as session:
            receipts = (
                await session.scalars(
                    select(KafkaInbox)
                    .where(KafkaInbox.source_id == runtime.source_id)
                    .order_by(KafkaInbox.offset)
                )
            ).all()
            assert len(receipts) == 3
            assert all(receipt.run_id is None and receipt.policy_id is None for receipt in receipts)
            routes = (
                await session.scalars(
                    select(KafkaMessageRoute)
                    .join(KafkaInbox, KafkaInbox.id == KafkaMessageRoute.message_id)
                    .where(KafkaInbox.source_id == runtime.source_id)
                    .order_by(KafkaInbox.offset)
                )
            ).all()
            assert [route.status for route in routes] == [
                InboxStatus.ACCEPTED,
                InboxStatus.ACCEPTED,
                InboxStatus.REJECTED,
            ]
            assert routes[0].run_id == routes[1].run_id
            assert routes[2].error_code == "INVALID_KAFKA_PAYLOAD"
            run_id = await session.scalar(select(Run.uid).where(Run.id == routes[0].run_id))
            assert run_id is not None
            assert (
                await session.scalar(
                    select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
                )
                == 1
            )
        runs = RunService(database, settings)
        claim = await runs.claim(run_id)
        assert claim is not None
        await runs.complete(
            claim,
            CompleteRunCommand(result={"score": 9}, trace=[], bundle_digest=claim.bundle_digest),
        )
        assert await bridge.results.prepare() == 1
        delivery = (await bridge.results.claim())[0]
        # 模拟 broker 已确认但进程未写回 outbox 的崩溃窗口；确实发送第一条实际消息。
        await producer.send_and_wait(
            output_topic, key=run_id.encode(), value=canonical_json(delivery.payload).encode()
        )
        async with database.sessions.begin() as session:
            await session.execute(
                update(KafkaOutbox)
                .where(KafkaOutbox.id == delivery.outbox_id)
                .values(lease_until=utcnow() - timedelta(seconds=1))
            )
        assert await bridge.publish_once() == 1
        received = []
        async with asyncio.timeout(15):
            while len(received) < 2:
                received.extend(
                    record
                    for records in (await output.getmany(timeout_ms=500)).values()
                    for record in records
                )
        assert len(received) == 2
        events = [json.loads(record.value) for record in received]
        assert events[0] == events[1]
        assert events[0]["event_id"] == "risk-result:" + run_id
        assert all(record.key == run_id.encode() for record in received)
        assert "inputs" not in events[0] and "trace" not in events[0]
        async with database.sessions() as session:
            receipt = await session.get(KafkaOutbox, delivery.outbox_id)
            assert receipt.status == OutboxStatus.SENT and receipt.attempt == 2
        assert await bridge.publish_once() == 0
        # 已提交 offset 的 consumer 重启后不会重新读取已接受记录。
        await registry.close()
        registry = make_registry()
        await registry.reconcile_once()
        assert await registry.poll_once() == 0
    finally:
        await registry.close()
        await bridge.close()
        await producer.stop()
        await output.stop()
        await admin.delete_topics([input_topic, output_topic])
        await admin.close()


async def create_second_adapter_policy(database, settings, actor):
    """第二个策略使用真实审核发布，证明同一原文可以绑定不同固定目标。"""
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="第二个协议策略", scenario=new_id()), actor
        )
        change = await rules.create(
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
        await rules.check(change.uid, revision, actor)
        await rules.submit_review(change.uid, revision, actor)
        await rules.approve(change.uid, revision, actor)
        await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
        return policy


def create_managed_registry(database, settings):
    """每个测试持有自己的客户端，平台与 broker 仍为真实隔离依赖。"""
    return ManagedConsumerRegistry(
        catalog=KafkaSubscriptionService(database, settings),
        ingress=KafkaIngressService(database, settings),
        credentials=DatabaseCredentialResolver(database, settings),
        options=ManagedKafkaSettings(_env_file=None, poll_timeout_ms=200),
        allowed_hosts=settings.outbound_host_allowlist,
    )


@pytest.mark.skipif(
    not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="显式配置真实测试 Kafka broker"
)
async def test_managed_kafka_enabled_topic_fanout_and_independent_recovery(adapter_context):
    database, settings, actor, _, _, policy_a, _ = adapter_context
    policy_b = await create_second_adapter_policy(database, settings, actor)
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    suffix = new_id()
    allowed, ignored = "managed-active-" + suffix, "managed-ignored-" + suffix
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    registry = create_managed_registry(database, settings)
    await admin.start()
    await admin.create_topics([NewTopic(allowed, 1, 1), NewTopic(ignored, 1, 1)])
    try:
        await producer.start()
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="扇出来源-" + suffix,
                    kind="kafka",
                    config=ConnectionConfig(kafka_bootstrap_servers=brokers),
                ),
                actor,
            )
        payload = {
            "business_id": "fanout-business",
            "request_id": new_id(),
            "scenario": "body-cannot-route",
            "subject_id": "customer",
            "event_time": datetime.now(UTC).isoformat(),
            "data": {"score": 7},
        }
        await producer.send_and_wait(allowed, canonical_json(payload).encode())
        await producer.send_and_wait(ignored, canonical_json(payload).encode())
        # Kafka 已确认实际存在消息，但只有数据源登记时不建立消费者，也没有台账。
        await registry.reconcile_once()
        assert registry.entries == {}
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KafkaInbox)
                    .where(KafkaInbox.tenant_id == actor.tenant_id)
                )
                == 0
            )
        triggers = KafkaTriggerService(database, settings)
        trigger_a = await triggers.create(
            CreateKafkaTriggerCommand(
                name="策略A",
                connection_id=connection["id"],
                connection_revision=1,
                topic=allowed,
                policy_id=policy_a.uid,
                initial_position=InitialPosition.EARLIEST,
            ),
            actor,
        )
        trigger_b = await triggers.create(
            CreateKafkaTriggerCommand(
                name="策略B",
                connection_id=connection["id"],
                connection_revision=1,
                topic=allowed,
                policy_id=policy_b.uid,
            ),
            actor,
        )
        assert trigger_a.subscription_id == trigger_b.subscription_id
        await registry.reconcile_once()
        assert len(registry.entries) == 1
        async with asyncio.timeout(20):
            while await registry.poll_once() == 0:
                pass
        async with database.sessions() as session:
            messages = (
                await session.scalars(
                    select(KafkaInbox).where(KafkaInbox.tenant_id == actor.tenant_id)
                )
            ).all()
            assert len(messages) == 1 and messages[0].topic == allowed
            routes = (
                await session.scalars(
                    select(KafkaMessageRoute).where(KafkaMessageRoute.message_id == messages[0].id)
                )
            ).all()
            assert len(routes) == 2 and {route.policy_id for route in routes} == {
                policy_a.id,
                policy_b.id,
            }
            message_id = messages[0].id
        # 接收后暂时失去一个发布指针，另一个策略仍能独立接受。
        async with database.sessions.begin() as session:
            await session.execute(
                update(Policy).where(Policy.id == policy_a.id).values(active_version=None)
            )
        service = KafkaRouteService(database, settings)
        for route in routes:
            await service.process(route.id, actor.tenant_id)
        async with database.sessions() as session:
            updated = (
                await session.scalars(
                    select(KafkaMessageRoute).where(KafkaMessageRoute.message_id == message_id)
                )
            ).all()
            by_policy = {route.policy_id: route for route in updated}
            assert by_policy[policy_a.id].status == InboxStatus.SUBMIT_RETRY_WAIT
            assert by_policy[policy_b.id].status == InboxStatus.ACCEPTED
            accepted_run = by_policy[policy_b.id].run_id
            assert accepted_run is not None
            bound = await session.get(Run, accepted_run)
            assert bound.scenario == policy_b.scenario
        reader = MessageReader(database)
        assert (await reader.list(MessageQuery(policy_id=policy_b.uid), actor)).total == 1
        assert (
            await reader.list(
                MessageQuery(policy_id=policy_a.uid, status=InboxStatus.ACCEPTED), actor
            )
        ).total == 0
        stats = await reader.statistics(MessageQuery(), actor)
        assert stats.total_messages == 1 and stats.total_routes == 2
        assert stats.stored_bytes == len(canonical_json(payload).encode())
        async with database.sessions.begin() as session:
            await session.execute(
                update(Policy).where(Policy.id == policy_a.id).values(active_version=1)
            )
            # 仅推进本测试分支的等待时刻，不扫其他租户或改成功分支。
            await session.execute(
                update(KafkaMessageRoute)
                .where(KafkaMessageRoute.id == by_policy[policy_a.id].id)
                .values(next_attempt_at=None)
            )
        await service.process(by_policy[policy_a.id].id, actor.tenant_id)
        async with database.sessions() as session:
            final = (
                await session.scalars(
                    select(KafkaMessageRoute).where(KafkaMessageRoute.message_id == message_id)
                )
            ).all()
            assert all(route.status == InboxStatus.ACCEPTED for route in final)
            assert (
                next(route.run_id for route in final if route.policy_id == policy_b.id)
                == accepted_run
            )
            assert (
                await session.scalar(
                    select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
                )
                == 2
            )
        for trigger in (trigger_a, trigger_b):
            await triggers.set_enabled(
                trigger.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=False), actor
            )
        await registry.reconcile_once()
        assert registry.entries == {}
        await producer.send_and_wait(
            allowed, canonical_json({**payload, "request_id": new_id()}).encode()
        )
        await registry.reconcile_once()
        assert await registry.poll_once() == 0
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KafkaInbox)
                    .where(KafkaInbox.tenant_id == actor.tenant_id)
                )
                == 1
            )
    finally:
        await registry.close()
        await producer.stop()
        await admin.delete_topics([allowed, ignored])
        await admin.close()


@pytest.mark.skipif(
    not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="显式配置真实测试 Kafka broker"
)
async def test_managed_kafka_latest_start_survives_capture_before_offset_restart(adapter_context):
    database, settings, actor, _, _, policy, _ = adapter_context
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    suffix, topic = new_id(), "managed-latest-" + new_id()
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    registry = create_managed_registry(database, settings)
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    try:
        await producer.start()
        payload = {
            "business_id": "latest-business",
            "request_id": new_id(),
            "subject_id": "customer",
            "event_time": datetime.now(UTC).isoformat(),
            "data": {"score": 1},
        }
        for _ in range(2):
            await producer.send_and_wait(topic, canonical_json(payload).encode())
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="最新来源-" + suffix,
                    kind="kafka",
                    config=ConnectionConfig(kafka_bootstrap_servers=brokers),
                ),
                actor,
            )
        trigger = await KafkaTriggerService(database, settings).create(
            CreateKafkaTriggerCommand(
                name="最新起点",
                connection_id=connection["id"],
                connection_revision=1,
                topic=topic,
                policy_id=policy.uid,
                initial_position=InitialPosition.LATEST,
            ),
            actor,
        )
        await registry.reconcile_once()
        managed = registry.entries[trigger.subscription_id].session
        async with asyncio.timeout(20):
            while not managed.ready_partitions:
                assert await registry.poll_once() == 0
        runtime = await KafkaSubscriptionService(database, settings).runtime(
            trigger.subscription_id
        )
        assert runtime is not None and dict(runtime.partition_offsets) == {0: 2}
        await producer.send_and_wait(
            topic, canonical_json({**payload, "request_id": new_id()}).encode()
        )
        driver = managed.driver
        assert isinstance(driver, KafkaConsumerDriver)
        async with asyncio.timeout(15):
            record = await driver.consumer.getone()
        assert record.offset == 2
        await KafkaIngressService(database, settings).receive(
            ReceiveKafkaCommand(
                subscription_id=runtime.id,
                expected_revision=runtime.revision,
                expected_credential_generation=runtime.credential_generation,
                record=InputRecord(
                    topic=topic,
                    partition=0,
                    offset=record.offset,
                    value=record.value,
                    key=record.key,
                    headers=tuple(record.headers),
                    timestamp=record.timestamp,
                ),
            )
        )
        assert await driver.committed(TopicPartition(topic, 0)) is None
        await registry.close()
        await producer.send_and_wait(
            topic, canonical_json({**payload, "request_id": new_id()}).encode()
        )
        registry = create_managed_registry(database, settings)
        await registry.reconcile_once()
        processed = 0
        async with asyncio.timeout(20):
            while processed < 2:
                processed += await registry.poll_once()
        async with database.sessions() as session:
            messages = (
                await session.scalars(
                    select(KafkaInbox)
                    .where(KafkaInbox.tenant_id == actor.tenant_id)
                    .order_by(KafkaInbox.offset)
                )
            ).all()
            assert [message.offset for message in messages] == [2, 3]
        current = await KafkaSubscriptionService(database, settings).runtime(
            trigger.subscription_id
        )
        assert current is not None and dict(current.partition_offsets) == {0: 2}
    finally:
        await registry.close()
        await producer.stop()
        await admin.delete_topics([topic])
        await admin.close()


@pytest.mark.skipif(
    not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="显式配置真实测试 Kafka broker"
)
async def test_managed_kafka_two_replicas_rebalance_without_duplicate_capture(adapter_context):
    """两个真实 consumer 共用订阅组，关闭分区持有者后由另一个继续接收。"""
    database, settings, actor, _, _, policy, _ = adapter_context
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    topic = "managed-rebalance-" + new_id()
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    first, second = (
        create_managed_registry(database, settings),
        create_managed_registry(database, settings),
    )
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    try:
        await producer.start()
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="再平衡来源-" + new_id(),
                    kind="kafka",
                    config=ConnectionConfig(kafka_bootstrap_servers=brokers),
                ),
                actor,
            )
        trigger = await KafkaTriggerService(database, settings).create(
            CreateKafkaTriggerCommand(
                name="组内转移",
                connection_id=connection["id"],
                connection_revision=1,
                topic=topic,
                policy_id=policy.uid,
                initial_position=InitialPosition.EARLIEST,
            ),
            actor,
        )
        await first.reconcile_once()
        await second.reconcile_once()
        first_session = first.entries[trigger.subscription_id].session
        second_session = second.entries[trigger.subscription_id].session
        async with asyncio.timeout(20):
            await asyncio.gather(
                first_session.assignment_ready.wait(), second_session.assignment_ready.wait()
            )
        assert len(first_session.ready_partitions) + len(second_session.ready_partitions) == 1
        payload = {
            "business_id": "rebalance-business",
            "request_id": new_id(),
            "subject_id": "customer",
            "event_time": datetime.now(UTC).isoformat(),
            "data": {"score": 5},
        }
        await producer.send_and_wait(topic, canonical_json(payload).encode())
        async with asyncio.timeout(20):
            while sum(await asyncio.gather(first.poll_once(), second.poll_once())) == 0:
                pass
        if first_session.ready_partitions:
            await first.close()
            remaining = second
        else:
            await second.close()
            remaining = first
        await producer.send_and_wait(
            topic, canonical_json({**payload, "request_id": new_id()}).encode()
        )
        async with asyncio.timeout(20):
            while await remaining.poll_once() == 0:
                pass
        async with database.sessions() as session:
            messages = (
                await session.scalars(
                    select(KafkaInbox)
                    .where(KafkaInbox.tenant_id == actor.tenant_id)
                    .order_by(KafkaInbox.offset)
                )
            ).all()
            assert [message.offset for message in messages] == [0, 1]
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KafkaMessageRoute)
                    .where(KafkaMessageRoute.tenant_id == actor.tenant_id)
                )
                == 2
            )
    finally:
        await first.close()
        await second.close()
        await producer.stop()
        await admin.delete_topics([topic])
        await admin.close()


@asynccontextmanager
async def mcp_endpoint(database, settings, *, allowed_policy_ids=None) -> AsyncGenerator[str, None]:
    """绑定真实本机随机端口，由 Uvicorn 执行 ASGI lifespan 与认证中间件。"""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    runtime = Runtime(database, settings)
    endpoint = RuleMCPServer(
        database,
        settings,
        MCPSettings(enabled=True, public_url=url, allowed_policy_ids=allowed_policy_ids),
        runtime.policy_runner,
    )

    @asynccontextmanager
    async def lifespan(app) -> AsyncGenerator[None, None]:
        async with endpoint.lifespan():
            yield

    app = Starlette(routes=[Mount("/", endpoint.app)], lifespan=lifespan)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        yield url
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        listener.close()
        await runtime.close()


async def test_mcp_real_protocol_rules_scopes_and_revocation(adapter_context):
    database, settings, admin, actor, key, policy, _ = adapter_context
    async with mcp_endpoint(database, settings, allowed_policy_ids=[policy.uid]) as url:
        async with httpx.AsyncClient() as anonymous:
            denied = await anonymous.post(
                url, json={"jsonrpc": "2.0", "method": "tools/list", "id": 1}
            )
            assert denied.status_code == 401
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + key}) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    assert len(names) == 9 and "rules.approve" not in names
                    listed = await client.call_tool("rules.list", {"limit": 10})
                    assert not listed.isError and listed.structuredContent["total"] == 1
                    candidate = await client.call_tool(
                        "rules.create_draft",
                        {
                            "policy_id": policy.uid,
                            "command": {
                                "base_version": 1,
                                "bundle": {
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
                                },
                            },
                        },
                    )
                    assert not candidate.isError
                    assert candidate.structuredContent["origin"] == "MCP_SERVICE"
                    change_id = candidate.structuredContent["id"]
                    checked = await client.call_tool(
                        "rules.check", {"change_id": change_id, "command": {"expected_revision": 1}}
                    )
                    assert not checked.isError
                    denied_simulation = await client.call_tool(
                        "rules.simulate",
                        {
                            "change_id": change_id,
                            "command": {
                                "business_id": "validation-business",
                                "expected_revision": 1,
                                "inputs": {"score": 22},
                            },
                        },
                    )
                    assert denied_simulation.isError
                    async with database.sessions.begin() as session:
                        await session.execute(
                            update(Identity)
                            .where(Identity.id == actor.internal_id)
                            .values(permissions=sorted(actor.permissions | {Permission.DATA_READ}))
                        )
                    simulated = await client.call_tool(
                        "rules.simulate",
                        {
                            "change_id": change_id,
                            "command": {
                                "business_id": "validation-business",
                                "expected_revision": 1,
                                "inputs": {"score": 22},
                            },
                        },
                    )
                    assert not simulated.isError and simulated.structuredContent["result"] == {
                        "score": 22
                    }
                    unapproved = await client.call_tool(
                        "rules.publish",
                        {"change_id": change_id, "command": {"idempotency_key": new_id()}},
                    )
                    assert unapproved.isError
                    cross_scope = await client.call_tool("rules.get", {"policy_id": new_id()})
                    assert cross_scope.isError
                    # 相同连接下权限降级必须立即生效，不能沿用 initialize 时的权限。
                    async with database.sessions.begin() as session:
                        await session.execute(
                            update(Identity)
                            .where(Identity.id == actor.internal_id)
                            .values(permissions=[Permission.READ])
                        )
                    denied_edit = await client.call_tool(
                        "rules.create_draft",
                        {"policy_id": policy.uid, "command": {"base_version": 1, "bundle": {}}},
                    )
                    assert denied_edit.isError
            async with database.sessions.begin() as session:
                await session.execute(
                    update(Identity).where(Identity.id == actor.internal_id).values(enabled=False)
                )
            revoked = await http.post(url, json={"jsonrpc": "2.0", "method": "tools/list", "id": 9})
            assert revoked.status_code == 401
