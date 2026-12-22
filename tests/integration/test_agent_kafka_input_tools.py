"""真实 MySQL 上核对 Kafka 配置工具的候选范围、纯预览与原子候选修订。"""

import pytest
import test_agent_policy_component_tools as policy_tools
from sqlalchemy import func, select
from test_agent_policy_component_tools import PolicyToolCase

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.kafka_triggers.contracts import InitialPosition
from agent_platform.modules.kafka_triggers.schemas import CreateKafkaTriggerCommand
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
policy_tool_case = policy_tools.policy_tool_case


async def source(case: PolicyToolCase, policy_id: str) -> str:
    """只登记合成来源，不访问 Broker；停用绑定允许尚未发布的目标策略。"""
    async with case.database.sessions() as session:
        connection = await ConnectionService(session, case.settings).create(
            CreateConnectionCommand(
                name="Kafka 输入工具来源",
                kind="kafka",
                config=ConnectionConfig(kafka_bootstrap_servers=["127.0.0.1:19092"]),
            ),
            case.actor,
        )
    trigger = await KafkaTriggerService(case.database, case.settings).create(
        CreateKafkaTriggerCommand(
            name="待发布的消息输入",
            connection_id=str(connection["id"]),
            connection_revision=1,
            topic=f"tool-{new_id()}",
            policy_id=policy_id,
            initial_position=InitialPosition.LATEST,
            enabled=False,
            message_schema={
                "type": "object",
                "properties": {
                    "event": {"type": "string"},
                    "order": {"type": "string"},
                    "user": {"type": "string"},
                    "time": {"type": "string", "format": "date-time"},
                    "amount": {"type": "number"},
                },
                "required": ["event", "order", "user", "time", "amount"],
            },
        ),
        case.actor,
    )
    return trigger.id


async def test_source_mapping_preview_and_patch_share_real_candidate_contract(policy_tool_case):
    """工具调用保留租户候选事实；预览有输出而无新增运行，patch 才推进修订。"""
    case = policy_tool_case
    policy_id, change_id = await case.draft()
    trigger_id = await source(case, policy_id)
    page = await case.call("rules.kafka_input_sources.list", {"change_id": change_id}, "sources")
    assert page["total"] == 1
    view = await case.call(
        "rules.kafka_input_sources.get",
        {"change_id": change_id, "trigger_id": trigger_id, "revision": 1},
        "source",
    )
    mapping: JsonObject = {
        "trigger_id": trigger_id,
        "source_revision": 1,
        "source_schema": view["message_schema"],
        "source_schema_digest": view["schema_digest"],
        "request": {
            "request_id": "/event", "business_id": "/order",
            "subject_id": "/user", "event_time": "/time",
        },
        "data": {"amount": "/amount"},
    }
    command: JsonObject = {
        "change_id": change_id,
        "mapping": mapping,
        "sample": {"event": "event-1", "order": "order-1", "user": "user-1", "time": "2026-11-02T10:00:00+08:00", "amount": 123},
    }
    async with case.database.sessions() as session:
        before = await session.scalar(select(func.count()).select_from(Run).where(Run.tenant_id == case.actor.tenant_id))
    result = await case.call("rules.kafka_inputs.preview", command, "preview")
    assert result["valid"] is True and result["execution_status"] == "NOT_RUN"
    assert result["inputs"]["amount"] == 123
    assert await case.call("rules.kafka_inputs.preview", command, "preview") == result
    async with case.database.sessions() as session:
        assert before == await session.scalar(select(func.count()).select_from(Run).where(Run.tenant_id == case.actor.tenant_id))
    patched = await case.call("rules.patch_draft", {
        "change_id": change_id, "expected_revision": 1,
        "actions": [{"action": "upsert_kafka_input", "mapping": mapping}],
    }, "patch")
    assert patched["revision"] == 2
    with pytest.raises(DomainError) as conflict:
        await case.call("rules.patch_draft", {
            "change_id": change_id, "expected_revision": 1,
            "actions": [{"action": "remove_kafka_input", "trigger_id": trigger_id}],
        }, "stale-patch")
    assert conflict.value.code == "REVISION_CONFLICT"


async def test_kafka_source_cannot_escape_policy_scope_or_forge_revision(policy_tool_case):
    """来源不是连接访问授权；跨策略来源、缩窄维护范围和猜测历史修订均拒绝。"""
    case = policy_tool_case
    first_policy, first_change = await case.draft()
    trigger_id = await source(case, first_policy)
    second_policy, second_change = await case.draft()
    with pytest.raises(DomainError):
        await case.call("rules.kafka_input_sources.get", {
            "change_id": second_change, "trigger_id": trigger_id, "revision": 1,
        }, "wrong-policy")
    with pytest.raises(DomainError):
        await case.call("rules.kafka_input_sources.get", {
            "change_id": first_change, "trigger_id": trigger_id, "revision": 999,
        }, "missing-revision")
    narrowed = case.config.model_copy(deep=True)
    narrowed.permissions.policy_scope = "selected"
    narrowed.permissions.policy_ids = [second_policy]
    with pytest.raises(DomainError) as denied:
        await case.gateway().run("rules.kafka_input_sources.list", {"change_id": first_change}, "scope", case.claim, narrowed)
    assert denied.value.code == "POLICY_SCOPE_FORBIDDEN"
