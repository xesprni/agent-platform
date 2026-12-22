"""真实MySQL验证画布入口投影的绑定、租户隔离、有界读取与只读事实。"""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from test_core import core as core

from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.applications.models import Application
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription, KafkaTrigger
from agent_platform.modules.schedules.models import Schedule
from agent_platform.modules.workflow_triggers.models import WorkflowTrigger
from agent_platform.modules.workflows.composition import WorkflowCompositionReader
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_entries_filter_binding_tenant_and_bound_each_kind(core):
    database, settings, actor = core
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="入口投影验证", scenario="composition-" + new_id()), actor
        )
        application = Application(
            tenant_id=actor.tenant_id,
            name="入口读取测试应用",
            service_identity_id=actor.internal_id,
            owner_identity_id=actor.internal_id,
            budgets={},
            enabled=False,
        )
        connection = Connection(
            tenant_id=actor.tenant_id, name="入口读取测试连接", kind="kafka", enabled=False
        )
        session.add_all([application, connection])
        await session.flush()
        for kind in ("HTTP", "WEBSOCKET"):
            session.add(
                WorkflowTrigger(
                    tenant_id=actor.tenant_id,
                    creation_key=new_id(),
                    creation_input_digest="a" * 64,
                    kind=kind,
                    name=kind + "入口",
                    policy_id=policy.id,
                    application_id=application.id,
                    enabled=False,
                )
            )
        session.add(
            WorkflowTrigger(
                tenant_id="other-" + new_id(),
                creation_key=new_id(),
                creation_input_digest="b" * 64,
                kind="HTTP",
                name="跨租户不得暴露",
                policy_id=policy.id,
                application_id=application.id,
                enabled=False,
            )
        )
        for index in range(22):
            subscription = KafkaTopicSubscription(
                tenant_id=actor.tenant_id,
                connection_id=connection.id,
                connection_revision=1,
                topic=f"metadata-only-{index}",
                source_id=new_id(),
                consumer_group=new_id(),
                initial_position="latest",
                service_identity_id=actor.internal_id,
            )
            session.add(subscription)
            await session.flush()
            session.add(
                KafkaTrigger(
                    tenant_id=actor.tenant_id,
                    name=f"Kafka入口{index}",
                    subscription_id=subscription.id,
                    policy_id=policy.id,
                    service_identity_id=actor.internal_id,
                    enabled=False,
                )
            )
        session.add(
            Schedule(
                tenant_id=actor.tenant_id,
                name="定时入口",
                definition={"parameters": {"policy_id": policy.uid}},
                enabled=False,
                service_identity_id=actor.internal_id,
                next_run_at=utcnow() + timedelta(days=365),
                effective_at=utcnow(),
            )
        )
        await session.commit()
        before = await session.scalar(select(func.count()).select_from(WorkflowTrigger))
        result = await WorkflowCompositionReader(session).entries(policy.uid, actor)
        assert result.total == 25 and len(result.items) == 23
        assert {entry.kind for entry in result.items} == {"http", "websocket", "kafka", "schedule"}
        assert not any(entry.enabled or entry.name == "跨租户不得暴露" for entry in result.items)
        assert await session.scalar(select(func.count()).select_from(WorkflowTrigger)) == before
        with pytest.raises(DomainError) as denied:
            await WorkflowCompositionReader(session).entries(
                policy.uid, actor.model_copy(update={"tenant_id": "outside"})
            )
        assert denied.value.status_code == 404
