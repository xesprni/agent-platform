"""真实SDK/ORM验证输入拒绝后同轮修正；仅模型传输为确定性替身。"""

import asyncio
import json
from copy import deepcopy

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select
from test_agent_policy_context import bundle
from test_agent_worker import ScriptedModel
from test_agent_worker import environment as environment

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentPolicyContext,
    CreateAgentCommand,
    CreateThreadCommand,
    ListResourceScope,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ResourcePermissions,
    ScopedToolOptions,
    SendMessageCommand,
)
from agent_platform.modules.agents.tools.lists import LIST_TOOL_SCHEMAS
from agent_platform.modules.agents.tools.rules import RULE_TOOL_SCHEMAS
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.schemas import CreateChangeCommand, CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.lists.contracts import CreateListCommand
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


class CorrectingModel(ScriptedModel):
    """真实图执行每一批；下一次模型请求必须携带前次工具错误及完整调用ID。"""

    batches: list[list[dict]] = []
    expected_errors: dict[str, str] = {}
    seen: dict[str, ToolMessage] = {}
    requests_seen: int = 0

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.seen = {message.tool_call_id: message for message in messages if isinstance(message, ToolMessage)}
        index = self.requests_seen
        self.requests_seen += 1
        if index < len(self.batches):
            message = AIMessage(content="", tool_calls=self.batches[index])
        else:
            for call_id, code in self.expected_errors.items():
                result = self.seen[call_id]
                assert result.status == "error"
                payload = json.loads(str(result.content))["error"]
                assert payload["recoverable"] is True and payload["code"] == code
            message = AIMessage(content="已保留此前成功操作并修正输入，未绕过执行或审核限制")
        return ChatResult(generations=[ChatGeneration(message=message)])


async def setup_case(environment, *, document=None, connection_command=None):
    """创建随机租户内静态连接定义，不向数据库数据源发送SQL。"""
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        connection = await ConnectionService(session, settings).create(connection_command or CreateConnectionCommand(
            name="仅静态候选绑定", kind="sql", config=ConnectionConfig(host="127.0.0.1", port=26436)), actor)
        snapshot = await ConnectionService(session, settings).snapshot(connection["id"], 1, actor)
        candidate_bundle = document or bundle()
        candidate_bundle["connections"] = {"dev_db": snapshot.model_dump(mode="json")}
        rules = RuleService(session, settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="工具纠错", scenario=new_id()), actor)
        candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=candidate_bundle), actor)
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="纠错传输替身", base_url="https://model.invalid/v1", model_ids=["fake"],
            credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=True, structured_output=False, temperature=False, top_p=False)), actor)
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id="fake"),
            tools=ScopedToolOptions(builtin=[name for name in RULE_TOOL_SCHEMAS if name != "rules.create_policy"] + list(LIST_TOOL_SCHEMAS) + ["connections.test"] + (["database.execute"] if connection_command is None else []),
                database_connections=[DatabaseExecutionBinding(binding_protocol_version=1, access_mode="database_account", connection_id=connection["id"], revision=1)] if connection_command is None else []),
            permissions=ResourcePermissions(policy_ids=[policy.uid], connection_ids=[connection["id"]], list_scope=ListResourceScope(mode="tenant")))
        config.execution.max_tokens = 500000
        config.memory.context_token_budget = 128000
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="输入纠错", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"], policy_context=AgentPolicyContext(
        policy_id=policy.uid, change_id=candidate.uid, expected_revision=1)), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="完成候选并解释错误", idempotency_key=new_id()), actor)
    return conversations, accepted, candidate.uid


def tool(name, call_id, **arguments):
    return {"name": name, "id": call_id, "args": arguments}


async def test_missing_alias_after_successes_keeps_receipts_and_continues(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    valid = {"connection_ref": "dev_db", "query": "SELECT 1 AS value"}
    model = CorrectingModel(batches=[[
        tool("data_operations_upsert", "first", operation_ref="first", operation=valid),
        tool("data_operations_upsert", "second", operation_ref="second", operation=valid),
        tool("data_operations_upsert", "bad-alias", operation_ref="probe", operation={**valid, "connection_ref": "90d_stats"}),
    ], [tool("rules_get", "read")], [tool("data_operations_upsert", "corrected", operation_ref="probe", operation=valid)]],
        expected_errors={"bad-alias": "CONNECTION_NOT_FOUND"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    observed = json.loads(str(model.seen["read"].content))["change"]
    assert observed["revision"] == 3 and set(observed["bundle"]["operations"]) == {"first", "second"}
    assert "别名" in str(model.seen["bad-alias"].content)
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 4 and set(candidate.bundle["operations"]) == {"first", "second", "probe"}
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))).all()
        assert {row.tool_call_id for row in receipts} == {"first", "second", "read", "corrected"}
        errors = (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"))).all()
        assert sum(row.payload.get("status") == "error" for row in errors) == 1


async def test_feature_compile_rejection_creates_no_child_and_model_can_repair(environment):
    database, settings, runtime, persistence, actor = environment
    bad = bundle()
    bad["graph"]["nodes"][0]["kind"] = "feature"
    bad["graph"]["nodes"][1]["config"] = {"input_schema": {"type": "object", "properties": {"score": {"type": "number", "x-feature-unit": "1"}}}}
    fixed = deepcopy(bad)
    fixed["graph"]["nodes"][0]["config"]["features"] = {"score": {
        "value_schema": {"type": "number"}, "unit": "1", "window": {"kind": "none"}, "missing": "fail",
        "freshness": {"kind": "not_applicable"}, "temporal": {"kind": "constant"}}}
    conversations, accepted, change_id = await setup_case(environment, document=bad)
    model = CorrectingModel(batches=[
        [tool("rules_simulate", "invalid-feature", business_id="static-rejection", inputs={})],
        [tool("rules_save_draft", "repair", bundle=fixed)],
        [tool("rules_simulate", "valid", business_id="corrected-simulation", inputs={})],
    ], expected_errors={"invalid-feature": "FEATURE_DECLARATION_MISSING"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    error = str(model.seen["invalid-feature"].content)
    assert "graph.nodes.feature.features" in error and "score" in error
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 2
        children = (await session.scalars(select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION"))).all()
        assert len(children) == 1 and children[0].business_id == "corrected-simulation"


async def test_candidate_error_families_rollback_entire_patch_and_continue(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    model = CorrectingModel(batches=[[
        tool("rules_rulesets_get", "missing", rule_ref="absent"),
        tool("rules_patch_draft", "dangling", actions=[
            {"action": "set_input_schema", "value": {"title": "不得部分保存"}},
            {"action": "add_edge", "edge": {"source": "missing", "target": "result"}}]),
        tool("rules_patch_draft", "bad-schema", actions=[{"action": "set_input_schema", "value": {"type": "invented"}}]),
    ], [tool("rules_rulesets_upsert", "success", rule_ref="retained", content={"nodes": []})]], expected_errors={
        "missing": "CANDIDATE_COMPONENT_NOT_FOUND", "dangling": "CANDIDATE_REFERENCE_INVALID", "bad-schema": "INVALID_SCHEMA"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 2 and not candidate.bundle["input_schema"]
        assert set(candidate.bundle["rules"]) == {"retained"} and not candidate.bundle["graph"]["edges"]


async def test_lists_value_duplicate_and_partial_schema_rejections_continue(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, _ = await setup_case(environment)
    async with database.sessions() as session:
        parent = await ListService(session).create(CreateListCommand.model_validate({
            "code": "case", "name": "成员纠错", "kind": "black", "fields": [
                {"name": "account", "label": "账号", "type": "string", "required": True}], "match_fields": ["account"]}), actor)
    model = CorrectingModel(batches=[[
        tool("lists_entries_create", "bad-value", list_id=parent.id, values={"account": 123}),
        tool("lists_update", "bad-definition", list_id=parent.id, expected_revision=1, match_fields=["absent"]),
    ], [tool("lists_entries_create", "good", list_id=parent.id, values={"account": "synthetic"})],
        [tool("lists_entries_create", "duplicate", list_id=parent.id, values={"account": "synthetic"})]],
        expected_errors={"bad-value": "LIST_FIELD_INVALID", "bad-definition": "LIST_FIELD_INVALID", "duplicate": "LIST_ENTRY_DUPLICATE"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        current = await ListService(session).get(parent.id, actor)
        assert current.revision == 1 and current.data_revision == 2


async def test_wrong_database_selection_is_feedback_without_sql_receipt(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, _ = await setup_case(environment)
    model = CorrectingModel(batches=[
        [tool("database_execute", "wrong-connection", connection_id=new_id(), sql="SELECT 1")],
        [tool("rules_get", "continue")],
    ], expected_errors={"wrong-connection": "DATABASE_ACCESS_DENIED"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.seen["continue"].status == "success"
    from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
    async with database.sessions() as session:
        assert (await session.scalars(select(DatabaseExecutionReceipt).where(DatabaseExecutionReceipt.tenant_id == actor.tenant_id))).all() == []


async def test_missing_binding_never_masks_revocation_or_post_execution_revalidation(environment):
    """同码输入选错与执行后失效有不同类型，实时撤权必须先于输入反馈。"""
    from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
    from agent_platform.modules.connections.doris_authorization import DatabaseAccountAuthorizer
    from agent_platform.modules.connections.doris_schemas import DatabaseToolContext
    from agent_platform.modules.connections.execution import SqlExecutionService
    from agent_platform.modules.identity.models import Identity
    from agent_platform.modules.runs.service import RunService
    from agent_platform.shared.contracts import DomainError, InputRejectedError

    database, settings, runtime, _, actor = environment
    _, accepted, _ = await setup_case(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    context = DatabaseToolContext(execution=claim.context, tool_call_id="wrong", bindings=())
    authorizer = DatabaseAccountAuthorizer(database, settings)
    with pytest.raises(InputRejectedError):
        await authorizer.authorize(new_id(), context)
    service = SqlExecutionService(database, authorizer, runtime.connectors)
    with pytest.raises(DomainError) as after_execution:
        await service._revalidate(new_id(), context)
    assert type(after_execution.value) is DomainError
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, actor.internal_id)
        identity.enabled = False
    with pytest.raises(DomainError) as revoked:
        await authorizer.authorize(new_id(), context)
    assert type(revoked.value) is DomainError
    assert RecoverableToolErrors.message(revoked.value, name="database_execute", tool_call_id="wrong") is None


async def test_unapproved_simulation_and_review_requirements_allow_static_completion(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    operation = {"connection_ref": "dev_db", "query": "SELECT 1 AS value", "outputs": {"value": "rows.0.value"},
        "features": {"value": {"value_schema": {"type": "integer"}, "unit": "1", "window": {"kind": "none"},
            "missing": "fail", "freshness": {"kind": "bounded", "max_age_seconds": 60}, "temporal": {
                "kind": "source", "event_time_path": "rows.0.event_time", "available_at_path": "rows.0.available_at", "watermark_path": "rows.0.watermark"}}}}
    model = CorrectingModel(batches=[
        [tool("data_operations_upsert", "save", operation_ref="new-query", operation=operation)],
        [tool("rules_simulate", "not-approved", business_id="no-external-execution", inputs={}),
         tool("rules_submit_review", "not-checked")],
        [tool("data_operations_validate", "static", operation_ref="new-query")],
    ], expected_errors={"not-approved": "SIMULATION_OPERATION_NOT_APPROVED", "not-checked": "CHECK_REQUIRED"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    static = json.loads(str(model.seen["static"].content))
    assert static["status"] == "VALID" and static["execution_status"] == "NOT_RUN"
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 2 and candidate.status == "DRAFT"
        assert (await session.scalars(select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION"))).all() == []


async def test_confirmed_http_probe_rejection_is_persisted_and_model_can_continue(environment):
    """真实本机HTTP明确503、资源关闭、ORM失败回执与SDK下一次推理。"""
    database, settings, runtime, persistence, actor = environment
    requests = []
    async def respond(reader, writer):
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        conversations, accepted, change_id = await setup_case(environment, connection_command=CreateConnectionCommand(
            name="明确失败的只读探针", kind="http", config=ConnectionConfig(base_url=f"http://127.0.0.1:{port}")))
        async with database.sessions() as session:
            candidate = await RuleService(session, settings).get(change_id, actor)
            connection_id = candidate.bundle["connections"]["dev_db"]["id"]
        model = CorrectingModel(batches=[
            [tool("connections_test", "probe", connection_id=connection_id, revision=1)],
            [tool("rules_get", "continue")],
        ], expected_errors={"probe": "CONNECTION_TEST_FAILED"})
        await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
        result = await conversations.get_run(accepted["id"], actor)
        assert result["status"] == "SUCCEEDED", result
        assert len(requests) == 1
        async with database.sessions() as session:
            run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
            receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id, AgentToolReceipt.tool_call_id == "probe"))
            assert receipt.result["receipt_status"] == "FAILED" and receipt.result["confirmed_probe_failure"] is True
    finally:
        server.close()
        await server.wait_closed()


async def test_real_zen_diagnostic_repairs_only_named_expression_in_same_run(environment):
    database, settings, runtime, persistence, actor = environment
    bad = bundle()
    aggregate = bad["graph"]["nodes"][0]
    aggregate["bindings"] = {"amount": "request.amount"}
    aggregate["config"]["expressions"] = {"retained": "amount + 7", "score": "amount * ("}
    fixed = deepcopy(bad)
    fixed["graph"]["nodes"][0]["config"]["expressions"]["score"] = "amount * 2"
    conversations, accepted, change_id = await setup_case(environment, document=bad)
    model = CorrectingModel(batches=[
        [tool("rules_check", "bad-check")],
        [tool("rules_simulate", "bad-expression", business_id="invalid-expression", inputs={"amount": 12})],
        [tool("rules_save_draft", "repair-field", bundle=fixed)],
        [tool("rules_check", "good-check"), tool("rules_simulate", "good-expression", business_id="fixed-expression", inputs={"amount": 12})],
    ], expected_errors={"bad-expression": "INVALID_EXPRESSION"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    path = 'graph.nodes["feature"].config.expressions["score"]'
    bad_report = json.loads(str(model.seen["bad-check"].content))["check_report"]
    assert path in bad_report["checks"][0]["message"]
    assert path in json.loads(str(model.seen["bad-expression"].content))["error"]["message"]
    good_report = json.loads(str(model.seen["good-check"].content))["check_report"]
    assert good_report["checks"][0]["status"] == "PASSED"
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.bundle["graph"]["nodes"][0]["config"]["expressions"] == {"retained": "amount + 7", "score": "amount * 2"}
        children = (await session.scalars(select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION"))).all()
        assert len(children) == 1 and children[0].business_id == "fixed-expression"
        assert children[0].status == "SUCCEEDED"


async def test_feature_unit_feedback_repairs_consumer_without_removing_feature_lineage(environment):
    database, settings, runtime, persistence, actor = environment
    bad = bundle()
    source = bad["graph"]["nodes"][0]
    source["kind"] = "feature"
    source["config"]["features"] = {"score": {
        "value_schema": {"type": "integer"}, "unit": "count", "window": {"kind": "none"},
        "missing": "fail", "freshness": {"kind": "not_applicable"}, "temporal": {"kind": "constant"},
    }}
    bad["graph"]["nodes"][1]["config"] = {"input_schema": {"properties": {"score": {"type": "number", "x-feature-unit": "CNY"}}}}
    fixed = deepcopy(bad)
    fixed["graph"]["nodes"][1]["config"]["input_schema"]["properties"]["score"]["x-feature-unit"] = "count"
    conversations, accepted, change_id = await setup_case(environment, document=bad)
    model = CorrectingModel(batches=[
        [tool("rules_simulate", "unit-error", business_id="wrong-unit", inputs={})],
        [tool("rules_save_draft", "repair-consumer", bundle=fixed)],
        [tool("rules_simulate", "correct-unit", business_id="fixed-unit", inputs={})],
    ], expected_errors={"unit-error": "FEATURE_UNIT_MISMATCH"})
    async with database.sessions() as session:
        original = await RuleService(session, settings).get(change_id, actor)
        saved_source = deepcopy(original.bundle["graph"]["nodes"][0])
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    message = json.loads(str(model.seen["unit-error"].content))["error"]["message"]
    assert 'graph.nodes["result"].bindings["score"]' in message
    assert 'input_schema.properties["score"].x-feature-unit' in message
    assert '"count"' in message and '"CNY"' in message
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.bundle["graph"]["nodes"][0] == saved_source
        children = (await session.scalars(select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION"))).all()
        assert len(children) == 1 and children[0].business_id == "fixed-unit"
        assert children[0].status == "SUCCEEDED"
