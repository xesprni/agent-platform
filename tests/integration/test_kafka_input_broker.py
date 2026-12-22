"""真实 Broker、受管理消费者、MySQL 分支与 Worker 的 Kafka 映射闭环。"""

import asyncio
import json
import os

import pytest
import test_kafka_triggers as triggers
from aiokafka import AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from sqlalchemy import select

from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_registry import ManagedConsumerRegistry
from agent_platform.adapters.kafka.models import InboxStatus
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import DatabaseCredentialResolver, Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.agents.builtin_skills import ZenJdmSkillTemplate
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.kafka_triggers.contracts import InitialPosition
from agent_platform.modules.kafka_triggers.ingress import KafkaIngressService
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaRouteAttempt
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    SetKafkaTriggerEnabledCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration
trigger_context = triggers.trigger_context


@pytest.mark.skipif(not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="需要显式指定隔离 Kafka Broker")
async def test_real_broker_mapping_worker_and_rejected_message_evidence(trigger_context):
    """真实消息映射后执行，重复事件幂等；非法业务值不会泄漏进拒绝诊断。"""
    database, settings, actor, _, policy, _, _ = trigger_context
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    topic = f"input-mapping-{new_id()}"
    assets = {item.path: item.content for item in ZenJdmSkillTemplate.command().files}
    bundle = json.loads(assets["examples/kafka-policy.json"])
    sample = json.loads(assets["examples/kafka-message.json"])
    schema = json.loads(assets["examples/kafka-schema.json"])
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    registry = ManagedConsumerRegistry(
        catalog=KafkaSubscriptionService(database, settings),
        ingress=KafkaIngressService(database, settings),
        credentials=DatabaseCredentialResolver(database, settings),
        options=ManagedKafkaSettings(_env_file=None, poll_timeout_ms=200),
        allowed_hosts=settings.outbound_host_allowlist,
    )
    runtime = Runtime(database, settings)
    trigger_service = KafkaTriggerService(database, settings)
    trigger = None
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    try:
        async with database.sessions() as session:
            connection = await ConnectionService(session, settings).create(
                CreateConnectionCommand(name="消息映射协议验收", kind="kafka", config=ConnectionConfig(kafka_bootstrap_servers=brokers)), actor
            )
        trigger = await trigger_service.create(CreateKafkaTriggerCommand(
            name="消息映射协议验收", connection_id=str(connection["id"]), connection_revision=1,
            policy_id=policy.uid, topic=topic, initial_position=InitialPosition.EARLIEST,
            message_schema=schema, enabled=False,
        ), actor)
        bundle["kafka_inputs"]["entries"][0]["trigger_id"] = trigger.id
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle, base_version=1), actor)
            revision = RevisionCommand(expected_revision=1)
            await rules.check(candidate.uid, revision, actor)
            await rules.submit_review(candidate.uid, revision, actor)
            await rules.approve(candidate.uid, revision, actor)
            await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
        trigger = await trigger_service.set_enabled(trigger.id, SetKafkaTriggerEnabledCommand(expected_revision=1, enabled=True), actor)
        await registry.reconcile_once()
        await producer.start()
        await producer.send_and_wait(topic, json.dumps(sample).encode())
        await producer.send_and_wait(topic, json.dumps(sample).encode())
        invalid = {**sample, "eventId": "INVALID-EVENT", "order": {**sample["order"], "amount": "PRIVATE_INVALID_VALUE"}}
        await producer.send_and_wait(topic, json.dumps(invalid).encode())
        route_service = KafkaRouteService(database, settings)
        async with asyncio.timeout(30):
            while True:
                await registry.poll_once()
                await route_service.tick()
                async with database.sessions() as session:
                    routes = (await session.scalars(select(KafkaMessageRoute).where(KafkaMessageRoute.tenant_id == actor.tenant_id))).all()
                if len(routes) == 3 and all(row.status in {InboxStatus.ACCEPTED, InboxStatus.REJECTED} for row in routes):
                    break
        accepted = [row for row in routes if row.status == InboxStatus.ACCEPTED]
        rejected = [row for row in routes if row.status == InboxStatus.REJECTED]
        assert len(accepted) == 2 and len(rejected) == 1
        assert accepted[0].run_id == accepted[1].run_id
        assert rejected[0].error_code == "KAFKA_SCHEMA_MISMATCH"
        async with database.sessions() as session:
            run = await session.get(Run, accepted[0].run_id)
            assert run is not None and run.policy_version == 2
            run_uid = run.uid
            attempts = (await session.scalars(select(KafkaRouteAttempt).where(KafkaRouteAttempt.route_id == rejected[0].id))).all()
            assert len(attempts) == 1 and attempts[0].input_evidence
            assert "PRIVATE_INVALID_VALUE" not in json.dumps(attempts[0].input_evidence)
        await WorkerExecutor(database, settings, runtime).execute(run_uid)
        async with database.sessions() as session:
            completed = await session.scalar(select(Run).where(Run.uid == run_uid))
            assert completed is not None and completed.status == "SUCCEEDED"
            assert completed.result == {"business_id": sample["order"]["id"], "amount": 1000}
            assert completed.inputs["amount"] == 1000
    finally:
        if trigger is not None:
            current = await trigger_service.get(trigger.id, actor)
            if current.enabled:
                await trigger_service.set_enabled(trigger.id, SetKafkaTriggerEnabledCommand(expected_revision=current.revision, enabled=False), actor)
        await registry.close()
        await producer.stop()
        await runtime.close()
        await admin.delete_topics([topic])
        await admin.close()
