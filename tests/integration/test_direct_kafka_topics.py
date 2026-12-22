"""真实平台库验证 Topic 自包含连接、加密认证与原子保存；不连接外部 Broker。"""

import json

import pytest
from sqlalchemy import func, select
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.kafka_triggers.direct_schemas import (
    CreateDirectTopicCommand,
    UpdateDirectTopicCommand,
)
from agent_platform.modules.kafka_triggers.direct_service import DirectKafkaTopicService
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription
from agent_platform.modules.kafka_triggers.schemas import SetKafkaTriggerEnabledCommand
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def command(first, second=None, enabled=False):
    routes = [{"name": "直接配置路由", "policy_id": first.uid}]
    if second:
        routes.append({"name": "第二条路由", "policy_id": second.uid})
    return CreateDirectTopicCommand.model_validate(
        {
            "operation_id": new_id(),
            "connection": {
                "bootstrap_servers": ["127.0.0.1:29092"],
                "security_protocol": "SASL_SSL",
                "sasl_mechanism": "SCRAM-SHA-256",
                "credential": {"username": "topic-user", "password": "fixture-password"},
            },
            "topic": "direct-topic",
            "consumer_group": f"consumer-{new_id()}",
            "initial_position": "EARLIEST",
            "enabled": enabled,
            "routes": routes,
        }
    )


async def test_direct_topic_credentials_are_encrypted_and_consumer_group_reaches_runtime(
    trigger_context,
):
    database, settings, actor, _, first, second, _ = trigger_context
    service = DirectKafkaTopicService(database, settings)
    body = command(first, second, enabled=True)
    result = await service.create(body, actor)
    assert len(result.routes) == 2
    assert result.source.consumer_group == body.consumer_group
    assert result.source.authentication_configured
    public = result.model_dump_json()
    assert (
        "fixture-password" not in public
        and "topic-user" not in public
        and "ciphertext" not in public
    )
    recovered = await service.by_operation(str(body.operation_id), actor)
    assert recovered.source.subscription_id == result.source.subscription_id
    runtime = await KafkaSubscriptionService(database, settings).runtime(
        result.source.subscription_id
    )
    assert runtime is not None and runtime.consumer_group == body.consumer_group
    assert runtime.connection.config.kafka_sasl_mechanism == "SCRAM-SHA-256"
    async with database.sessions() as session:
        row = await ConnectionService(session, settings).get(result.source.connection_id, actor)
        assert row.credential_ciphertext and "fixture-password" not in row.credential_ciphertext
        credential, _ = await ConnectionService(session, settings).resolve_credentials(
            runtime.connection, actor.tenant_id
        )
        assert credential.username == "topic-user" and credential.password == "fixture-password"
        revision = await session.scalar(
            select(ConnectionRevision).where(ConnectionRevision.connection_id == row.id)
        )
        assert "fixture-password" not in json.dumps(
            revision.config
        ) and "topic-user" not in json.dumps(revision.config)
    with pytest.raises(DomainError):
        await service.by_operation(
            str(body.operation_id), actor.model_copy(update={"tenant_id": "different-tenant"})
        )


async def test_direct_topic_late_rule_failure_rolls_back_connection_and_subscription(
    trigger_context,
):
    database, settings, actor, _, first, _, _ = trigger_context
    service = DirectKafkaTopicService(database, settings)
    body = command(first)
    data = body.model_dump(mode="json")
    data["routes"].append(
        {"name": "不存在的 Workflow", "policy_id": "ffffffff-ffff-4fff-bfff-ffffffffffff"}
    )
    with pytest.raises(DomainError):
        await service.create(CreateDirectTopicCommand.model_validate(data), actor)
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Connection)
                .where(Connection.uid == str(body.operation_id))
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(KafkaTopicSubscription)
                .where(KafkaTopicSubscription.tenant_id == actor.tenant_id)
            )
            == 0
        )


async def test_direct_topic_update_requires_new_password_when_sasl_endpoint_changes(
    trigger_context,
):
    database, settings, actor, _, first, _, _ = trigger_context
    service = DirectKafkaTopicService(database, settings)
    body = command(first, enabled=True)
    created = await service.create(body, actor)
    route = created.routes[0]
    patch = UpdateDirectTopicCommand.model_validate(
        {
            "operation_id": new_id(),
            "expected_subscription_revision": 1,
            "expected_route_revision": route.revision,
            "connection": {
                "bootstrap_servers": ["127.0.0.1:29092"],
                "security_protocol": "SASL_SSL",
                "sasl_mechanism": "SCRAM-SHA-512",
            },
            "topic": body.topic,
            "consumer_group": body.consumer_group,
            "route": {"name": "修改后的路由", "policy_id": first.uid},
        }
    )
    with pytest.raises(DomainError, match="请先停止"):
        await service.update(route.id, patch, actor)
    stopped = await KafkaTriggerService(database, settings).set_enabled(
        route.id,
        SetKafkaTriggerEnabledCommand(expected_revision=route.revision, enabled=False),
        actor,
    )
    stopped_patch = patch.model_copy(update={"expected_route_revision": stopped.revision})
    with pytest.raises(DomainError, match="重新填写用户名和密码"):
        await service.update(route.id, stopped_patch, actor)

    explicit_data = stopped_patch.model_dump(mode="json")
    explicit_data["connection"]["credential"] = {
        "username": "topic-user-new",
        "password": "fixture-password-new",
    }
    explicit_patch = UpdateDirectTopicCommand.model_validate(explicit_data)
    result = await service.update(route.id, explicit_patch, actor)
    assert result.source.subscription_id == created.source.subscription_id
    assert (
        result.source.consumer_group == body.consumer_group
        and result.source.initial_position == "EARLIEST"
    )
    assert result.source.subscription_revision == 2
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        snapshot = await connections.snapshot(result.source.connection_id, 1, actor)
        credential, _ = await connections.resolve_credentials(snapshot, actor.tenant_id)
        assert credential.username == "topic-user-new" and credential.password == "fixture-password-new"
    with pytest.raises(DomainError, match="既有 Topic"):
        await service.update(
            route.id,
            patch.model_copy(
                update={
                    "expected_subscription_revision": 2,
                    "expected_route_revision": result.routes[0].revision,
                    "consumer_group": "changed-group",
                }
            ),
            actor,
        )
