"""真实 MySQL 验证按消息内容分流、无命中确认、固定集合与预览无副作用。"""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from test_kafka_triggers import capture, record, trigger_command
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.kafka_triggers.contracts import IngressStatus
from agent_platform.modules.kafka_triggers.message_routing import MessageRoutingRule
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaTrigger
from agent_platform.modules.kafka_triggers.reader import KafkaRouteReader
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.routing_preview import MessageRoutingPreview
from agent_platform.modules.kafka_triggers.schemas import (
    CreateTopicRoutesCommand,
    KafkaTriggerQuery,
    PreviewMessageRoutesCommand,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import MessageQuery
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def condition(value):
    return MessageRoutingRule.model_validate(
        {
            "mode": "ALL",
            "conditions": [{"pointer": "/data/event_type", "operator": "EQ", "value": value}],
        }
    )


def payload(event_type):
    return json.dumps(
        {
            "business_id": "order-routing",
            "request_id": new_id(),
            "subject_id": "subject",
            "event_time": datetime.now(UTC).isoformat(),
            "data": {"event_type": event_type, "score": 9},
        }
    ).encode()


async def test_topic_routes_dispatch_different_workflows_and_preserve_skipped_message(
    trigger_context,
):
    database, settings, actor, connection_id, first, second, _ = trigger_context
    service = KafkaTriggerService(database, settings)
    command = CreateTopicRoutesCommand(
        routes=[
            trigger_command(connection_id, first.uid).model_copy(
                update={"name": "提现路由", "routing_rule": condition("withdrawal")}
            ),
            trigger_command(connection_id, second.uid).model_copy(
                update={"name": "充值路由", "routing_rule": condition("deposit")}
            ),
        ]
    )
    created = await service.create_topic_routes(command, actor)
    assert created.total == 2
    subscription_id = created.items[0].subscription_id
    captured = []
    for offset, (event_type, expected_policy) in enumerate(
        (("withdrawal", first.uid), ("deposit", second.uid))
    ):
        receipt = await capture(
            database, settings, subscription_id, record(offset, value=payload(event_type))
        )
        assert receipt.status == IngressStatus.STORED and receipt.route_count == 1
        routes = await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
        assert [route.policy_id for route in routes.items] == [expected_policy]
        captured.append(receipt)
    skipped_record = record(2, value=payload("other"))
    skipped = await capture(database, settings, subscription_id, skipped_record)
    assert skipped.status == IngressStatus.FILTERED and skipped.route_count == 0
    assert (
        await MessageReader(database).get(skipped.message_id, actor)
    ).status == InboxStatus.IGNORED
    assert (
        await MessageReader(database).list(MessageQuery(status=InboxStatus.IGNORED), actor)
    ).total == 1
    assert (await MessageReader(database).list(MessageQuery(), actor)).total == 3
    # 改为全匹配后，已明确忽略的旧消息也不能重新匹配或补造分支。
    configured = next(item for item in created.items if item.policy_id == first.uid)
    await service.update(
        configured.id, UpdateKafkaTriggerCommand(expected_revision=1, routing_rule=None), actor
    )
    repeated = await capture(database, settings, subscription_id, skipped_record)
    assert repeated.status == IngressStatus.FILTERED and repeated.message_id == skipped.message_id
    assert (
        await KafkaRouteReader(database).list(skipped.message_id, MessageQuery(), actor)
    ).total == 0
    # 真正接受到各自 Workflow 的持久运行，不把预览当执行结果。
    assert await KafkaRouteService(database, settings).tick() == 2
    for receipt, policy_id in zip(captured, (first.uid, second.uid), strict=True):
        routes = await KafkaRouteReader(database).list(receipt.message_id, MessageQuery(), actor)
        assert routes.items[0].policy_id == policy_id
        assert routes.items[0].run_id is not None
        runtime = Runtime(database, settings)
        try:
            await WorkerExecutor(database, settings, runtime).execute(routes.items[0].run_id)
        finally:
            await runtime.close()
        result = await RunService(database, settings).get(routes.items[0].run_id, actor)
        assert result.status == "SUCCEEDED", result.error
        assert result.result == {"score": 9}
    page = await service.list(KafkaTriggerQuery(topic="configured-topic"), actor)
    assert [item.consumed_messages for item in page.items] == [1, 1]


async def test_preview_validates_schema_and_does_not_create_work(trigger_context):
    database, _, actor, _, first, second, _ = trigger_context

    async def counts():
        async with database.sessions() as session:
            result = []
            for model in (Run, KafkaInbox, KafkaMessageRoute):
                result.append(
                    await session.scalar(
                        select(func.count())
                        .select_from(model)
                        .where(model.tenant_id == actor.tenant_id)
                    )
                )
            return tuple(result)

    before = await counts()
    preview = MessageRoutingPreview(database)
    command = PreviewMessageRoutesCommand.model_validate(
        {
            "sample": payload("withdrawal").decode(),
            "message_schema": {"type": "object", "required": ["data"]},
            "routes": [
                {"name": "提现", "policy_id": first.uid, "routing_rule": condition("withdrawal")},
                {"name": "充值", "policy_id": second.uid, "routing_rule": condition("deposit")},
            ],
        }
    )
    result = await preview.preview(command, actor)
    assert result.valid_json and result.schema_valid
    assert [route.matched for route in result.routes] == [True, False]
    invalid = await preview.preview(command.model_copy(update={"sample": "{"}), actor)
    assert not invalid.valid_json and not any(route.matched for route in invalid.routes)
    mismatch = await preview.preview(
        command.model_copy(update={"message_schema": {"type": "object", "required": ["missing"]}}),
        actor,
    )
    assert not mismatch.schema_valid
    assert await counts() == before
    foreign = command.model_copy(
        update={"routes": [command.routes[0].model_copy(update={"policy_id": new_id()})]}
    )
    with pytest.raises(DomainError, match="请选择当前租户可见"):
        await preview.preview(foreign, actor)


async def test_topic_route_batch_is_atomic_on_late_policy_failure(trigger_context):
    database, settings, actor, connection_id, first, _, _ = trigger_context
    service = KafkaTriggerService(database, settings)
    commands = CreateTopicRoutesCommand(
        routes=[
            trigger_command(connection_id, first.uid),
            trigger_command(connection_id, "ffffffff-ffff-4fff-bfff-ffffffffffff"),
        ]
    )
    with pytest.raises(DomainError):
        await service.create_topic_routes(commands, actor)
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(KafkaTrigger)
                .where(KafkaTrigger.tenant_id == actor.tenant_id)
            )
            == 0
        )
