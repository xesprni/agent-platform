"""资源工具的真实拒绝来源、SDK继续推理及执行后保护；不访问外部业务源。"""

import json

import pytest
from agent_run_fixtures import accepted_agent_run
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import delete, func, select
from test_agent_kafka_input_tools import source
from test_agent_list_tools import definition
from test_agent_list_tools import list_gateway_case as list_gateway_case
from test_agent_policy_component_tools import policy_tool_case as policy_tool_case
from test_agent_skill_tools import skill_gateway_case as skill_gateway_case
from test_agent_worker import ScriptedModel
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import (
    AgentAssetRevision,
    AgentEvent,
    AgentRun,
    AgentToolReceipt,
)
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ListResourceScope,
    ResourcePermissions,
    ScopedToolOptions,
    SkillResourceScope,
)
from agent_platform.modules.agents.tools.connections import AgentConnectionGateway
from agent_platform.modules.agents.tools.database_receipts import AgentDatabaseReceiptGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.connections.models import ConnectionRevision
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError, ToolFeedbackError

pytestmark = pytest.mark.integration


class ResourceCorrectionModel(ScriptedModel):
    """先成功创建，再读取错误目标；模型收到真实错误后显式发起纠正调用。"""

    resource: str
    observed_error: JsonObject = {}
    requests_seen: int = 0

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.requests_seen += 1
        received = {item.tool_call_id: item for item in messages if isinstance(item, ToolMessage)}
        if "created" not in received:
            name = "lists_create" if self.resource == "list" else "skills_create"
            arguments = definition("resource-feedback") if self.resource == "list" else {"name": "修订反馈", "content": "首版"}
            call_id = "created"
        else:
            created = json.loads(str(received["created"].content))
            if "rejected" not in received:
                name = "lists_entries_get" if self.resource == "list" else "skills_get"
                arguments = ({"list_id": created["id"], "entry_id": new_id()} if self.resource == "list"
                             else {"skill_id": created["id"], "revision": 99})
                call_id = "rejected"
            elif "corrected" not in received:
                assert received["rejected"].status == "error"
                self.observed_error = json.loads(str(received["rejected"].content))["error"]
                name = "lists_get" if self.resource == "list" else "skills_get"
                arguments = ({"list_id": created["id"]} if self.resource == "list"
                             else {"skill_id": created["id"], "revision": 1})
                call_id = "corrected"
            else:
                assert received["corrected"].status == "success"
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已纠正读取目标；此前创建仅执行一次"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[
            {"name": name, "args": arguments, "id": call_id},
        ]))])


@pytest.mark.parametrize("resource,error_code", [("list", "LIST_ENTRY_NOT_FOUND"), ("skill", "ASSET_REVISION_NOT_FOUND")])
async def test_resource_lookup_rejection_reaches_next_model_without_repeating_create(environment, resource, error_code):
    database, settings, runtime, persistence, actor = environment
    tools = ["lists.create", "lists.get", "lists.entries.get"] if resource == "list" else ["skills.create", "skills.get"]
    config = AgentConfig(tools=ScopedToolOptions(builtin=tools), permissions=ResourcePermissions(
        list_scope=ListResourceScope(mode="tenant"), skill_scope=SkillResourceScope(mode="tenant")))
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = 200000
    parent = await accepted_agent_run((database, settings, actor), config, scenario="resource-feedback")
    model = ResourceCorrectionModel(resource=resource)
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(parent.uid)
    result = await ConversationService(database, settings).get_run(parent.uid, actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 4 and model.observed_error["code"] == error_code
    assert model.observed_error["recoverable"] is True and model.observed_error["next_action"]
    async with database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert {row.tool_call_id for row in receipts} == {"created", "corrected"}
        extension = await session.get(AgentRun, parent.id)
        assert extension is not None and extension.tool_calls == 3
        completed = (await session.scalars(select(AgentEvent.payload).where(
            AgentEvent.run_id == parent.id, AgentEvent.type == "tool.completed"))).all()
        assert [(event["tool_call_id"], event["status"]) for event in completed] == [
            ("created", "success"), ("rejected", "error"), ("corrected", "success")]


@pytest.mark.parametrize("name,extra", [
    ("lists.get", {}), ("lists.update", {"expected_revision": 1, "name": "未保存"}),
    ("lists.delete", {"expected_revision": 1}), ("lists.entries.list", {}),
    ("lists.entries.get", {"entry_id": "missing"}),
    ("lists.entries.create", {"values": {"merchant_id": "m", "device_id": "d"}}),
    ("lists.entries.update", {"entry_id": "missing", "expected_revision": 1, "reason": "未保存"}),
    ("lists.entries.delete", {"entry_id": "missing", "expected_revision": 1}),
    ("lists.match", {"values": {"merchant_id": "m", "device_id": "d"}}),
])
async def test_list_missing_target_is_feedback_after_authorization(list_gateway_case, name, extra):
    case = list_gateway_case
    with pytest.raises(InputRejectedError) as refused:
        await case.call(name, {"list_id": new_id(), **extra}, "missing-target")
    assert refused.value.code == "LIST_NOT_FOUND"
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id)) == 0


@pytest.mark.parametrize("name,extra", [
    ("skills.get", {}), ("skills.list_versions", {}),
    ("skills.update", {"expected_revision": 1, "name": "未保存"}),
    ("skills.delete", {"expected_revision": 1, "reason": "明确拒绝的合成删除"}),
])
async def test_skill_missing_target_is_feedback_after_authorization(skill_gateway_case, name, extra):
    case = skill_gateway_case
    with pytest.raises(InputRejectedError) as refused:
        await case.call(name, {"skill_id": new_id(), **extra}, "missing-target")
    assert refused.value.code == "ASSET_NOT_FOUND"


async def test_deleted_skill_update_explains_read_only_history(skill_gateway_case):
    case = skill_gateway_case
    created = await case.call("skills.create", {"name": "删除后反馈", "content": "保留历史"}, "create")
    identifier = str(created["id"])
    await case.call("skills.delete", {"skill_id": identifier, "expected_revision": 1, "reason": "合成删除说明"}, "delete")
    with pytest.raises(InputRejectedError) as refused:
        await case.call("skills.update", {"skill_id": identifier, "expected_revision": 2, "name": "不应保存"}, "update")
    assert refused.value.code == "ASSET_DELETED" and "只能读取历史" in refused.value.correction
    assert (await case.call("skills.get", {"skill_id": identifier, "revision": 1}, "history"))["config"]["content"] == "保留历史"


async def test_current_skill_revision_corruption_is_not_input_feedback(skill_gateway_case):
    """当前版本缺失属于存储完整性故障，不能与模型显式选错历史版本混同。"""
    case = skill_gateway_case
    created = await case.call("skills.create", {"name": "当前版本完整性", "content": "正文"}, "create")
    async with case.database.sessions.begin() as session:
        row = await AgentAssetService(session, case.settings).get(str(created["id"]), "skill", case.actor)
        await session.execute(delete(AgentAssetRevision).where(AgentAssetRevision.asset_id == row.id))
    with pytest.raises(DomainError) as refused:
        await case.call("skills.get", {"skill_id": str(created["id"])}, "current")
    assert refused.value.code == "ASSET_REVISION_NOT_FOUND" and not isinstance(refused.value, ToolFeedbackError)


async def connection_case(environment):
    """仅登记本例不可连接的 SQL 目标；测试不得发出探测或 SQL。"""
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        connection = await ConnectionService(session, settings).create(CreateConnectionCommand(
            name="拒绝前零探测", kind="sql", config=ConnectionConfig(host="127.0.0.1", port=1)), actor)
    identifier = str(connection["id"])
    config = AgentConfig(tools=ScopedToolOptions(builtin=["connections.list", "connections.get", "connections.test"]),
                         permissions=ResourcePermissions(connection_ids=[identifier]))
    parent = await accepted_agent_run((database, settings, actor), config, scenario="connection-rejection")
    claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    return config, claim, identifier


async def test_connection_missing_revision_is_feedback_before_probe(environment, monkeypatch):
    from agent_platform.modules.connections.inspection import ConnectionInspectionService

    database, settings, _, _, _ = environment
    config, claim, identifier = await connection_case(environment)
    async def forbid_probe(*args, **kwargs):
        pytest.fail("参数拒绝不能发送连接探测")
    monkeypatch.setattr(ConnectionInspectionService, "probe", forbid_probe)
    with pytest.raises(InputRejectedError) as refused:
        await AgentConnectionGateway(database, settings).run("connections.test", {
            "connection_id": identifier, "revision": 999,
        }, "bad-revision", claim, config)
    assert refused.value.code == "CONNECTION_REVISION_NOT_FOUND"
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id)) == 0


async def test_existing_probe_receipt_missing_revision_stays_fatal(environment):
    """同一公开错误码在已受理探测的回执重验时不能伪装为未执行。"""
    database, settings, _, _, actor = environment
    config, claim, identifier = await connection_case(environment)
    gateway = AgentConnectionGateway(database, settings)
    arguments: JsonObject = {"connection_id": identifier, "revision": 1}
    call = gateway.access.prepare("connections.test", arguments, "pending", claim, config)
    async with database.sessions.begin() as session:
        await gateway.access.save(session, call, claim, {"receipt_status": "PENDING"})
        row = await ConnectionService(session, settings).get(identifier, actor)
        await session.execute(delete(ConnectionRevision).where(ConnectionRevision.connection_id == row.id))
    with pytest.raises(DomainError) as refused:
        await gateway.run("connections.test", arguments, "pending", claim, config)
    assert refused.value.code == "CONNECTION_REVISION_NOT_FOUND" and not isinstance(refused.value, ToolFeedbackError)


async def test_kafka_source_rejection_remains_pure_and_does_not_change_candidate(policy_tool_case):
    case = policy_tool_case
    policy_id, change_id = await case.draft()
    trigger_id = await source(case, policy_id)
    with pytest.raises(InputRejectedError) as refused:
        await case.call("rules.kafka_input_sources.get", {
            "change_id": change_id, "trigger_id": trigger_id, "revision": 999,
        }, "bad-source")
    assert refused.value.code == "KAFKA_MAPPING_SOURCE_UNAVAILABLE"
    actual = await case.call("rules.kafka_input_sources.get", {
        "change_id": change_id, "trigger_id": trigger_id, "revision": 1,
    }, "corrected-source")
    assert actual["revision"] == 1 and actual["source_revision"] == 1
    mapping: JsonObject = {
        "trigger_id": trigger_id, "source_revision": 1, "source_schema": actual["message_schema"],
        "source_schema_digest": "0" * 64,
        "request": {"request_id": "/event", "business_id": "/order", "subject_id": "/user", "event_time": "/time"},
        "data": {"amount": "/amount"},
    }
    with pytest.raises(InputRejectedError) as preview:
        await case.call("rules.kafka_inputs.preview", {
            "change_id": change_id, "mapping": mapping, "sample": {},
        }, "forged-preview")
    assert preview.value.code == "KAFKA_MAPPING_SOURCE_UNAVAILABLE"
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id,
            AgentToolReceipt.tool_call_id.in_(["bad-source", "forged-preview"]))) == 0


async def test_missing_database_receipt_does_not_imply_original_sql_was_not_executed(environment):
    database, settings, _, _, actor = environment
    config = AgentConfig(tools=ScopedToolOptions(builtin=["database.receipts.list", "database.receipts.get"]))
    parent = await accepted_agent_run((database, settings, actor), config, scenario="receipt-rejection")
    claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    with pytest.raises(ToolFeedbackError) as refused:
        await AgentDatabaseReceiptGateway(database, settings).run("database.receipts.get", {
            "execution_id": new_id(),
        }, "missing-receipt", claim, config)
    feedback = RecoverableToolErrors.message(refused.value, name="database_receipts_get", tool_call_id="missing-receipt")
    assert feedback is not None and feedback.status == "error"
    assert "不能证明原命令未执行" in json.loads(str(feedback.content))["error"]["next_action"]


class ExplicitCorrectionModel(ScriptedModel):
    """消费真实拒绝后发起指定的只读新调用，不自动重放被拒绝动作。"""

    rejected_name: str
    rejected_arguments: JsonObject
    corrected_name: str
    corrected_arguments: JsonObject
    expected_code: str
    observed: bool = False

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        received = {item.tool_call_id: item for item in messages if isinstance(item, ToolMessage)}
        if "rejected" not in received:
            name, arguments, call_id = self.rejected_name, self.rejected_arguments, "rejected"
        elif "corrected" not in received:
            refusal = received["rejected"]
            assert refusal.status == "error"
            error = json.loads(str(refusal.content))["error"]
            assert error["code"] == self.expected_code and error["next_action"]
            self.observed = True
            name, arguments, call_id = self.corrected_name, self.corrected_arguments, "corrected"
        else:
            assert received["corrected"].status == "success"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已按反馈核对精确来源；未重发被拒绝动作"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[
            {"name": name, "args": arguments, "id": call_id},
        ]))])


async def test_connection_revision_feedback_reaches_model_without_network(environment, monkeypatch):
    from agent_platform.modules.connections.inspection import ConnectionInspectionService

    database, settings, runtime, persistence, actor = environment
    config, _, identifier = await connection_case(environment)
    config.execution.max_tokens = 200000
    config.memory.context_token_budget = 128000
    parent = await accepted_agent_run((database, settings, actor), config, scenario="connection-feedback-sdk")
    async def forbid_probe(*args, **kwargs):
        pytest.fail("写前缺修订拒绝不允许发出探测")
    monkeypatch.setattr(ConnectionInspectionService, "probe", forbid_probe)
    model = ExplicitCorrectionModel(rejected_name="connections_test", rejected_arguments={
        "connection_id": identifier, "revision": 999,
    }, corrected_name="connections_get", corrected_arguments={"connection_id": identifier, "revision": 1},
        expected_code="CONNECTION_REVISION_NOT_FOUND")
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(parent.uid)
    result = await ConversationService(database, settings).get_run(parent.uid, actor)
    assert result["status"] == "SUCCEEDED" and model.observed, result
    async with database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert [row.tool_call_id for row in receipts] == ["corrected"]


async def test_kafka_source_feedback_reaches_next_model(policy_tool_case):
    from agent_platform.adapters.agent_runtime.persistence import (
        AgentPersistenceFactory,
        PersistenceOptions,
    )

    case = policy_tool_case
    policy_id, change_id = await case.draft()
    trigger_id = await source(case, policy_id)
    config = case.config.model_copy(deep=True)
    config.tools.builtin = ["rules.kafka_input_sources.get"]
    parent = await accepted_agent_run((case.database, case.settings, case.actor), config, scenario="kafka-feedback-sdk")
    model = ExplicitCorrectionModel(rejected_name="rules_kafka_input_sources_get", rejected_arguments={
        "change_id": change_id, "trigger_id": trigger_id, "revision": 999,
    }, corrected_name="rules_kafka_input_sources_get", corrected_arguments={
        "change_id": change_id, "trigger_id": trigger_id, "revision": 1,
    }, expected_code="KAFKA_MAPPING_SOURCE_UNAVAILABLE")
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=case.settings.database_url)).open()
    try:
        await AgentWorker(case.database, case.settings, case.runtime, persistence, model_override=model).execute(parent.uid)
        result = await ConversationService(case.database, case.settings).get_run(parent.uid, case.actor)
        assert result["status"] == "SUCCEEDED" and model.observed, result
    finally:
        await persistence.close()


async def test_list_external_cas_remains_fatal(list_gateway_case):
    case = list_gateway_case
    created = await case.call("lists.create", definition("cas"), "create")
    await case.call("lists.update", {"list_id": created["id"], "expected_revision": 1, "name": "新名称"}, "update")
    with pytest.raises(DomainError) as refused:
        await case.call("lists.update", {"list_id": created["id"], "expected_revision": 1, "name": "旧参数"}, "stale")
    assert refused.value.code == "REVISION_CONFLICT" and not isinstance(refused.value, ToolFeedbackError)


async def test_skill_external_cas_remains_fatal(skill_gateway_case):
    case = skill_gateway_case
    created = await case.call("skills.create", {"name": "CAS", "content": "初版"}, "create")
    await case.call("skills.update", {"skill_id": created["id"], "expected_revision": 1, "content": "新版"}, "update")
    with pytest.raises(DomainError) as refused:
        await case.call("skills.update", {"skill_id": created["id"], "expected_revision": 1, "content": "旧参数"}, "stale")
    assert refused.value.code == "REVISION_CONFLICT" and not isinstance(refused.value, ToolFeedbackError)
