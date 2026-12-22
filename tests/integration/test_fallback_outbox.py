"""真实 Kafka 验证旧 outbox 通路按固定包选择 v1/v2，补发不重算兜底。"""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from pydantic import SecretStr
from sqlalchemy import update
from test_external_adapters import adapter_context  # noqa: F401

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.models import KafkaOutbox
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.entrypoints.kafka.bridge import KafkaBridge
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import ClassifiedExecutionError, FailureOrigin
from agent_platform.shared.json import canonical_json

pytestmark = pytest.mark.integration


@pytest.mark.skipif(not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="需要真实 Kafka")
@pytest.mark.parametrize("fallback", [None, {}, {"score": 17}])
async def test_legacy_outbox_keeps_fixed_result_and_version_on_redelivery(
    adapter_context,  # noqa: F811
    fallback,
):
    database, settings, admin_actor, _, token, policy, change_id = adapter_context
    if fallback is not None:
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            previous = await rules.get(change_id, admin_actor)
            candidate = await rules.create(
                policy.uid,
                CreateChangeCommand(
                    base_version=1,
                    bundle={**previous.bundle, "fallback": {"result": fallback}},
                ),
                admin_actor,
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(candidate.uid, revision, admin_actor)
            await rules.submit_review(candidate.uid, revision, admin_actor)
            await rules.approve(candidate.uid, revision, admin_actor)
            await rules.publish(
                candidate.uid, PublishCommand(idempotency_key=new_id()), admin_actor
            )
    async with database.sessions() as session:
        actor = await IdentityService(session, settings).authenticate(token)
    runs = RunService(database, settings)
    run = await runs.submit(
        EvaluationCommand(
            business_id="fallback-outbox",
            request_id=new_id(),
            scenario=policy.scenario,
            subject_id="synthetic-customer",
            event_time=datetime.now(UTC),
            data={"score": 90},
        ),
        actor,
    )
    claim = await runs.claim(run.uid)
    assert claim is not None
    await runs.fail(
        claim,
        ClassifiedExecutionError(
            DomainError("RULE_EVALUATION_ERROR", "合成规则错误"), FailureOrigin.EXECUTION
        ),
    )
    brokers = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    topic = "test-fallback-outbox-" + new_id()
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    kafka = KafkaSettings(
        enabled=True, bootstrap_servers=brokers, output_topic=topic, service_token=SecretStr(token)
    )
    bridge = KafkaBridge(database, settings, kafka)
    consumer = AIOKafkaConsumer(
        topic, bootstrap_servers=brokers, group_id=new_id(), auto_offset_reset="earliest"
    )
    producer = AIOKafkaProducer(bootstrap_servers=brokers)
    await consumer.start()
    await producer.start()
    try:
        await bridge.start()
        assert await bridge.results.prepare() == 1
        delivery = (await bridge.results.claim())[0]
        frozen = delivery.payload
        assert frozen["execution_status"] == "FAILED"
        assert frozen["error"]["code"] == "RULE_EVALUATION_ERROR"
        if fallback is None:
            assert frozen["schema_version"] == 1 and frozen["result"] is None
            assert "result_source" not in frozen and "execution_result" not in frozen
        else:
            assert frozen["schema_version"] == 2 and frozen["result"] == fallback
            assert frozen["result_source"] == "FALLBACK" and frozen["execution_result"] is None
        # broker 已收而平台未确认的真实窗口：后续重发必须保持同一事件正文。
        await producer.send_and_wait(
            topic, key=run.uid.encode(), value=canonical_json(frozen).encode()
        )
        async with database.sessions.begin() as session:
            await session.execute(
                update(KafkaOutbox)
                .where(
                    KafkaOutbox.id == delivery.outbox_id, KafkaOutbox.tenant_id == actor.tenant_id
                )
                .values(lease_until=utcnow() - timedelta(seconds=1))
            )
        assert await bridge.publish_once() == 1
        async with asyncio.timeout(15):
            received = [await consumer.getone(), await consumer.getone()]
        assert [json.loads(item.value) for item in received] == [frozen, frozen]
        assert all(item.key.decode() == run.uid for item in received)
        assert await bridge.publish_once() == 0
    finally:
        await bridge.close()
        await producer.stop()
        await consumer.stop()
        await admin.delete_topics([topic])
        await admin.close()
