"""真实 MySQL 验证 Kafka Topic 身份的大小写精确筛选。"""

import pytest
from test_kafka_triggers import capture, record, trigger_command
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import MessageQuery

pytestmark = pytest.mark.integration


async def test_message_topic_filter_preserves_case_sensitive_identity(trigger_context) -> None:
    """两个仅大小写不同的 Topic 是不同来源，目录与统计不能因库默认CI合并。"""
    database, settings, actor, connection_id, policy, _, _ = trigger_context
    triggers = KafkaTriggerService(database, settings)
    base = trigger_command(connection_id, policy.uid)
    for topic in ("configured-topic", "Configured-Topic"):
        configured = await triggers.create(base.model_copy(update={"topic": topic}), actor)
        receipt = await capture(database, settings, configured.subscription_id, record(topic=topic))
        assert receipt.route_count == 1
    reader = MessageReader(database)
    for topic in ("configured-topic", "Configured-Topic"):
        query = MessageQuery(topic=topic)
        messages = await reader.list(query, actor)
        assert messages.total == 1 and len(messages.items) == 1
        assert messages.items[0].topic == topic
        summary = await reader.statistics(query, actor)
        assert summary.total_messages == 1 and summary.total_routes == 1


async def test_trigger_directory_counts_unique_messages_and_observes_consumers(
    trigger_context,
) -> None:
    """实库计数与真实 Redis 心跳：多策略不串计数，重投不重复，过期不伪装运行中。"""
    import time

    from agent_platform.adapters.kafka.consumer_health import KafkaConsumerHealth
    from agent_platform.modules.kafka_triggers.contracts import ConsumerRuntimeStatus
    from agent_platform.modules.kafka_triggers.schemas import (
        KafkaTriggerQuery,
        SetKafkaTriggerEnabledCommand,
    )
    from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService

    database, settings, actor, connection_id, first, second, _ = trigger_context
    service = KafkaTriggerService(database, settings)
    first_trigger = await service.create(trigger_command(connection_id, first.uid), actor)
    await service.create(trigger_command(connection_id, second.uid), actor)
    other_topic = await service.create(
        trigger_command(connection_id, first.uid).model_copy(update={"topic": "other-topic"}), actor
    )
    message = record()
    for _ in range(2):
        receipt = await capture(database, settings, first_trigger.subscription_id, message)
        assert receipt.route_count == 2
    runtime = await KafkaSubscriptionService(database, settings).runtime(
        first_trigger.subscription_id
    )
    assert runtime is not None
    healthy = KafkaConsumerHealth(settings.redis_url)
    failing = KafkaConsumerHealth(settings.redis_url)
    try:
        await healthy.report(runtime, ConsumerRuntimeStatus.RUNNING)
        await failing.report(runtime, ConsumerRuntimeStatus.ERROR)
        page = await service.list(KafkaTriggerQuery(topic=runtime.topic), actor)
        assert page.total == 2
        assert all(item.consumed_messages == 1 for item in page.items)
        assert all(item.runtime_status == ConsumerRuntimeStatus.RUNNING for item in page.items)
        assert (await service.get(other_topic.id, actor)).consumed_messages == 0
        isolated = await healthy.read_many("another-tenant", [(runtime.id, runtime.revision)])
        assert isolated[(runtime.id, runtime.revision)] == ConsumerRuntimeStatus.UNKNOWN
        changed = await healthy.read_many(actor.tenant_id, [(runtime.id, runtime.revision + 1)])
        assert changed[(runtime.id, runtime.revision + 1)] == ConsumerRuntimeStatus.UNKNOWN
        await healthy.report(runtime, None)
        assert (
            await service.get(first_trigger.id, actor)
        ).runtime_status == ConsumerRuntimeStatus.ERROR
        key = failing._key(actor.tenant_id, runtime.id, runtime.revision)
        await failing.redis.zadd(key, {f"{failing.reporter}:ERROR": time.time() - 91})
        assert (
            await service.get(first_trigger.id, actor)
        ).runtime_status == ConsumerRuntimeStatus.UNKNOWN
        await service.set_enabled(
            first_trigger.id,
            SetKafkaTriggerEnabledCommand(expected_revision=first_trigger.revision, enabled=False),
            actor,
        )
        stopped = await service.get(first_trigger.id, actor)
        assert stopped.runtime_status == ConsumerRuntimeStatus.STOPPED
        assert stopped.consumed_messages == 1
    finally:
        await healthy.report(runtime, None)
        await failing.report(runtime, None)
        await healthy.close()
        await failing.close()


async def test_consumer_telemetry_failure_is_unknown_not_a_directory_failure() -> None:
    """遥测库不可用降级为未上报，不暴露错误连接信息。"""
    from agent_platform.adapters.kafka.consumer_health import KafkaConsumerHealth

    health = KafkaConsumerHealth("redis://127.0.0.1:1/0")
    try:
        assert await health.read_many("tenant", [("subscription", 1)]) == {}
    finally:
        await health.close()
