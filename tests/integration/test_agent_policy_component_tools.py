"""真实本机MySQL的策略/组件工具：固定范围、局部CAS、回执原子性及治理兼容。"""

import asyncio
import json
import os
from dataclasses import dataclass, replace

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentListQuery,
    AgentPolicyContext,
    CreateThreadCommand,
    ResourcePermissions,
    ScopedToolOptions,
    SendMessageCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.tools.components import CandidateToolAdapter
from agent_platform.modules.agents.tools.factory import AgentToolFactory
from agent_platform.modules.agents.tools.policy_management import PolicyManagementAdapter
from agent_platform.modules.agents.tools.rules import RULE_TOOL_SCHEMAS, RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Publication
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.history.access import AgentHistoryAccess
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


def computation_bundle(value: int = 1) -> JsonObject:
    """仅使用真实ZEN纯计算，不访问任何来源。"""
    return {"schema_version": 2, "graph": {"nodes": [
        {"id": "score", "kind": "aggregate", "config": {"expressions": {"value": str(value)}}},
        {"id": "result", "kind": "output", "bindings": {"value": "nodes.score.value"}},
    ], "edges": []}}


@dataclass(frozen=True, kw_only=True)
class PolicyToolCase:
    """每例使用随机租户、真实Profile/线程/Agent父运行。"""

    database: Database
    settings: Settings
    runtime: Runtime
    actor: Actor
    config: AgentConfig
    claim: RunClaim

    def gateway(self) -> RuleToolGateway:
        return RuleToolGateway(self.database, self.settings, self.runtime.policy_runner)

    async def call(self, name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await self.gateway().run(name, arguments, call_id, self.claim, self.config)

    async def draft(self, *, bundle: JsonObject | None = None) -> tuple[str, str]:
        policy = await self.call("rules.create_policy", {"name": "合成策略", "scenario": new_id()}, new_id())
        created = await self.call("rules.create_draft", {"policy_id": str(policy["id"]),
            "bundle": bundle if bundle is not None else computation_bundle()}, new_id())
        return str(policy["id"]), str(created["id"])


@pytest.fixture
async def policy_tool_case():
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host in {"127.0.0.1", "::1"} and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))
    database = Database(settings)
    runtime = Runtime(database, settings)
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"policy-tool-{new_id()}", username="policy-tool", permissions=frozenset(Permission)))
    config = AgentConfig(tools=ScopedToolOptions(builtin=list(RULE_TOOL_SCHEMAS)),
        permissions=ResourcePermissions(policy_scope="tenant"))
    config.execution.max_tokens = 200000
    config.memory.context_token_budget = 128000
    try:
        parent = await accepted_agent_run((database, settings, actor), config, scenario="policy-tools")
        claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        yield PolicyToolCase(database=database, settings=settings, runtime=runtime, actor=actor, config=config, claim=claim)
    finally:
        async with database.sessions.begin() as session:
            await session.execute(update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False))
        await runtime.close()
        await database.close()


async def test_tenant_creation_is_atomic_idempotent_and_does_not_grant_history(policy_tool_case):
    case = policy_tool_case
    command = {"name": "创建一次", "scenario": new_id()}
    first, repeated = await asyncio.gather(case.call("rules.create_policy", command, "create"), case.call("rules.create_policy", command, "create"))
    assert first == repeated and first["active_version"] is None
    page = await case.call("rules.list", {"limit": 1}, "directory")
    assert page["total"] == 1 and page["items"][0]["id"] == first["id"]
    with pytest.raises(DomainError) as conflict:
        await case.call("rules.create_policy", {"name": "不同参数", "scenario": new_id()}, "create")
    assert conflict.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    async with case.database.sessions() as session:
        scope = await AgentHistoryAccess.scope(session, case.claim, case.config, case.actor)
        assert not scope.policy_ids
        profiles = await AgentProfileService(session, case.settings).list(case.actor, AgentListQuery(policy_id=str(first["id"])))
        assert profiles["total"] == 1 and profiles["items"][0]["active_policy_scope"] == "tenant"


async def test_components_keep_other_explicit_content_and_compare_revision(policy_tool_case):
    case = policy_tool_case
    policy_id, change_id = await case.draft(bundle={"schema_version": 2, "input_schema": {"title": "显式业务配置"}})
    original = {"change_id": change_id, "expected_revision": 1, "rule_ref": "draft", "content": {"nodes": []}}
    saved = await case.call("rules.rulesets.upsert", original, "rule")
    assert saved["id"] == change_id and saved["revision"] == 2
    assert await case.call("rules.rulesets.upsert", original, "rule") == saved
    read = await case.call("rules.get", {"policy_id": policy_id, "change_id": change_id}, "get")
    assert read["change"]["bundle"]["input_schema"] == {"title": "显式业务配置"}
    with pytest.raises(DomainError) as stale:
        await case.call("rules.rulesets.delete", {"change_id": change_id, "expected_revision": 1, "rule_ref": "draft"}, "stale")
    assert stale.value.code == "REVISION_CONFLICT"
    directory = await case.call("rules.rulesets.list", {"change_id": change_id, "limit": 1}, "rules")
    assert directory["total"] == 1 and directory["revision"] == 2
    drafts = await case.call("rules.list_drafts", {"policy_id": policy_id}, "drafts")
    assert drafts["items"][0]["id"] == change_id and "bundle" not in drafts["items"][0]


async def test_component_racing_cas_and_receipt_failure_roll_back(policy_tool_case, monkeypatch):
    case = policy_tool_case
    _, change_id = await case.draft()
    def command(name: str) -> JsonObject:
        return {"change_id": change_id, "expected_revision": 1, "rule_ref": name, "content": {"nodes": []}}
    outcomes = await asyncio.gather(case.call("rules.rulesets.upsert", command("left"), "left"),
                                    case.call("rules.rulesets.upsert", command("right"), "right"), return_exceptions=True)
    assert sum(isinstance(item, dict) for item in outcomes) == 1
    assert sum(isinstance(item, DomainError) and item.code == "REVISION_CONFLICT" for item in outcomes) == 1
    execute = CandidateToolAdapter.execute
    async def fail_after_save(self, session, name, arguments, actor):
        await execute(self, session, name, arguments, actor)
        raise DomainError("SYNTHETIC_RECEIPT_FAILURE", "合成回执保存失败")
    monkeypatch.setattr(CandidateToolAdapter, "execute", fail_after_save)
    with pytest.raises(DomainError):
        await case.call("rules.rulesets.upsert", {**command("rolled-back"), "expected_revision": 2}, "rollback")
    async with case.database.sessions() as session:
        current = await RuleService(session, case.settings).get(change_id, case.actor)
        assert current.revision == 2 and "rolled-back" not in current.bundle["rules"]
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id, AgentToolReceipt.tool_call_id == "rollback")) == 0
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.resource_id == change_id, AuditRecord.action == "change.save")) == 1


async def test_policy_write_and_audit_rollback_when_receipt_cannot_complete(policy_tool_case, monkeypatch):
    case = policy_tool_case
    execute = PolicyManagementAdapter.execute
    async def fail_after_create(self, session, arguments, actor, **options):
        await execute(self, session, arguments, actor, **options)
        raise DomainError("SYNTHETIC_RECEIPT_FAILURE", "合成回执保存失败")
    monkeypatch.setattr(PolicyManagementAdapter, "execute", fail_after_create)
    with pytest.raises(DomainError):
        await case.call("rules.create_policy", {"name": "不会保存", "scenario": new_id()}, "failure")
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Policy).where(Policy.tenant_id == case.actor.tenant_id)) == 0
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == case.actor.tenant_id, AuditRecord.action == "policy.create")) == 0


async def test_selected_scope_cannot_be_broadened_by_supplied_config_or_cross_tenant(policy_tool_case):
    case = policy_tool_case
    allowed, _ = await case.draft()
    other, _ = await case.draft()
    selected = case.config.model_copy(deep=True)
    selected.tools.builtin.remove("rules.create_policy")
    selected.permissions = ResourcePermissions(policy_ids=[allowed])
    parent = await accepted_agent_run((case.database, case.settings, case.actor), selected, scenario="selected-policies")
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    page = await case.gateway().run("rules.list", {"limit": 1}, "page", claim, case.config)
    assert page["total"] == 1 and page["items"][0]["id"] == allowed
    cached_drafts = await case.gateway().run("rules.list_drafts", {}, "drafts-scope", claim, case.config)
    assert cached_drafts["total"] == 1
    narrowed = selected.model_copy(deep=True)
    narrowed.permissions.policy_ids = []
    with pytest.raises(DomainError) as changed_scope:
        await case.gateway().run("rules.list_drafts", {}, "drafts-scope", claim, narrowed)
    assert changed_scope.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    empty = await case.gateway().run("rules.list_drafts", {}, "fresh-narrowed", claim, narrowed)
    assert empty["total"] == 0
    with pytest.raises(DomainError) as denied:
        await case.gateway().run("rules.get", {"policy_id": other}, "denied", claim, case.config)
    assert denied.value.code == "POLICY_SCOPE_FORBIDDEN"
    foreign = await persisted_actor(case.database, ActorFixtureOptions(uid=new_id(), tenant_id=f"foreign-{new_id()}", username="foreign", permissions=case.actor.permissions))
    async with case.database.sessions() as session:
        target = await RuleService(session, case.settings).create_policy(CreatePolicyCommand(name="其他租户", scenario=new_id()), foreign)
    with pytest.raises(DomainError) as hidden:
        await case.call("rules.get", {"policy_id": target.uid}, "foreign")
    # 只读工具统一将不可见目标映射为可纠正的POLICY_NOT_FOUND，不泄露跨租户正文。
    assert hidden.value.code == "POLICY_NOT_FOUND" and hidden.value.status_code == 404


@pytest.mark.parametrize("fixed_mode", ["selected", "tenant"])
async def test_legacy_policy_directory_receipt_cannot_disclose_a_broader_scope(policy_tool_case, fixed_mode):
    """页内ID仍被允许时，旧total也不能泄露被收回的策略数量。"""
    case = policy_tool_case
    first, _ = await case.draft()
    second, _ = await case.draft()
    fixed = case.config.model_copy(deep=True)
    fixed.tools.builtin.remove("rules.create_policy")
    fixed.permissions = ResourcePermissions(policy_scope=fixed_mode,
                                           policy_ids=[first, second] if fixed_mode == "selected" else [])
    parent = await accepted_agent_run((case.database, case.settings, case.actor), fixed,
                                      scenario="legacy-directory-scope")
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    gateway = case.gateway()
    original = await gateway.run("rules.list", {"limit": 1}, "wide", claim, fixed)
    assert original["total"] == 2 and len(original["items"]) == 1
    async with case.database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id, AgentToolReceipt.tool_call_id == "wide"))
        assert receipt is not None
        assert receipt.input_digest == digest({
            "name": "rules.list", "arguments": {"offset": 0, "limit": 1},
        })
    narrowed = fixed.model_copy(deep=True)
    narrowed.permissions.policy_scope = "selected"
    narrowed.permissions.policy_ids = [str(original["items"][0]["id"])]
    with pytest.raises(DomainError) as old_scope:
        await gateway.run("rules.list", {"limit": 1}, "wide", claim, narrowed)
    assert old_scope.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    fresh = await gateway.run("rules.list", {"limit": 1}, "narrow", claim, narrowed)
    assert fresh["total"] == 1 and fresh["items"] == original["items"]
    assert await gateway.run("rules.list", {"limit": 1}, "narrow", claim, narrowed) == fresh
    assert await gateway.run("rules.list", {"limit": 1}, "wide", claim, fixed) == original


async def test_new_data_operation_validates_without_execution_and_simulation_stays_governed(policy_tool_case):
    case = policy_tool_case
    async with case.database.sessions() as session:
        connection = await ConnectionService(session, case.settings).create(CreateConnectionCommand(
            name="本机静态定义", kind="sql", config=ConnectionConfig(host="127.0.0.1", port=13306)), case.actor)
    # 接受新固定Profile修订，旧父运行不能借传入config获得连接。
    config = case.config.model_copy(deep=True)
    config.permissions.connection_ids = [str(connection["id"])]
    parent = await accepted_agent_run((case.database, case.settings, case.actor), config, scenario="data-operation-tools")
    claim = await RunService(case.database, case.settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    gateway = case.gateway()
    async def call(name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await gateway.run(name, arguments, call_id, claim, config)
    policy = await call("rules.create_policy", {"name": "新取数", "scenario": new_id()}, "create-policy")
    draft = await call("rules.create_draft", {"policy_id": str(policy["id"]), "bundle": computation_bundle()}, "create-draft")
    change_id = str(draft["id"])
    await call("rules.patch_draft", {"change_id": change_id, "expected_revision": 1, "actions": [
        {"action": "bind_connection", "alias": "source", "connection_id": str(connection["id"]), "revision": 1},
    ]}, "bind")
    await call("data_operations.upsert", {"change_id": change_id, "expected_revision": 2,
        "operation_ref": "query", "operation": {"connection_ref": "source", "query": "SELECT 1 AS value",
            "outputs": {"value": "rows.0.value"}, "features": {"value": {
                "value_schema": {"type": "integer"}, "unit": "1", "window": {"kind": "none"},
                "missing": "fail", "freshness": {"kind": "bounded", "max_age_seconds": 60},
                "temporal": {"kind": "source", "event_time_path": "rows.0.event_time",
                    "available_at_path": "rows.0.available_at", "watermark_path": "rows.0.watermark"},
            }}}}, "operation")
    validated = await call("data_operations.validate", {"change_id": change_id, "operation_ref": "query"}, "validate")
    assert validated["execution_status"] == "NOT_RUN" and validated["status"] == "VALID"
    with pytest.raises(DomainError) as unapproved:
        await call("rules.simulate", {"change_id": change_id, "expected_revision": 3, "business_id": "synthetic-new-source", "inputs": {}}, "simulate")
    assert unapproved.value.code == "SIMULATION_OPERATION_NOT_APPROVED"


async def test_lifecycle_reuses_reviewed_versions_and_keeps_delete_history(policy_tool_case):
    case = policy_tool_case
    policy_id, first = await case.draft()
    async with case.database.sessions() as session:
        rules = RuleService(session, case.settings)
        for number, change_id in [(1, first), (2, None)]:
            if change_id is None:
                change = await rules.create(policy_id, CreateChangeCommand(bundle=computation_bundle(2), base_version=1), case.actor)
                change_id = change.uid
            command = RevisionCommand(expected_revision=1)
            await rules.check(change_id, command, case.actor)
            await rules.submit_review(change_id, command, case.actor)
            await rules.approve(change_id, command, case.actor)
            publication = await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), case.actor)
            assert publication.version == number
    versions = await case.call("rules.list_versions", {"policy_id": policy_id}, "versions")
    assert versions["total"] == 2 and all("bundle" not in item for item in versions["items"])
    rollback = {"policy_id": policy_id, "target_version": 1, "expected_version": 2, "reason": "回到已审核版本"}
    result = await case.call("rules.rollback", rollback, "rollback")
    assert result["version"] == 1 and await case.call("rules.rollback", rollback, "rollback") == result
    with pytest.raises(DomainError) as stale:
        await case.call("rules.delete_policy", {"policy_id": policy_id, "expected_active_version": 2, "reason": "错误期望版本应拒绝"}, "stale-delete")
    assert stale.value.code == "REVISION_CONFLICT"
    deleted = await case.call("rules.delete_policy", {"policy_id": policy_id, "expected_active_version": 1, "reason": "合成策略验收结束"}, "delete")
    assert deleted["deleted"] is True
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Publication).where(Publication.policy_id == select(Policy.id).where(Policy.uid == policy_id).scalar_subquery())) == 3
    assert (await case.call("rules.list_versions", {"policy_id": policy_id}, "history-after-delete"))["total"] == 2


async def test_new_online_tools_are_hidden_and_rejected_in_analysis_and_revoked_receipts(policy_tool_case):
    case = policy_tool_case
    policy_id, _ = await case.draft()
    claim = replace(case.claim, mode="ANALYSIS")
    factory = AgentToolFactory(case.database, case.settings, case.runtime, claim)
    tools = {item.name for item in await factory.build()}
    assert not {"rules_publish", "rules_rollback", "rules_delete_policy"} & tools
    for name in ["rules.rollback", "rules.delete_policy"]:
        with pytest.raises(DomainError) as denied:
            await case.gateway().run(name, {}, new_id(), claim, case.config)
        assert denied.value.code == "AGENT_ANALYSIS_TOOL_DENIED"
    await case.call("rules.get", {"policy_id": policy_id}, "cached")
    async with case.database.sessions.begin() as session:
        await session.execute(update(Identity).where(Identity.id == case.actor.internal_id).values(enabled=False))
    with pytest.raises(DomainError) as revoked:
        await case.call("rules.get", {"policy_id": policy_id}, "cached")
    assert revoked.value.code == "IDENTITY_REVOKED"


async def test_bound_component_schema_defaults_advance_only_own_receipts(policy_tool_case):
    case = policy_tool_case
    policy_id, change_id = await case.draft()
    context = AgentPolicyContext(policy_id=policy_id, change_id=change_id, expected_revision=1)
    conversations = ConversationService(case.database, case.settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=str(case.claim.bundle["profile_id"]), policy_context=context), case.actor)
    accepted = await conversations.send(str(thread["id"]), SendMessageCommand(content="局部修改当前候选", idempotency_key=new_id()), case.actor)
    claim = await RunService(case.database, case.settings).claim(str(accepted["id"]), kind="AGENT")
    assert claim is not None
    factory = AgentToolFactory(case.database, case.settings, case.runtime, claim)
    tools = {tool.name: tool for tool in await factory.build()}
    schema = tools["rules_rulesets_upsert"].args
    assert "change_id" in schema and "expected_revision" in schema
    schema_contract = RULE_TOOL_SCHEMAS["rules.rulesets.upsert"].model_json_schema()
    assert "change_id" not in schema_contract["required"] and "expected_revision" not in schema_contract["required"]
    gateway = case.gateway()
    arguments: JsonObject = {"rule_ref": "first", "content": {"nodes": []}}
    first = await gateway.run("rules.rulesets.upsert", arguments, "first", claim, case.config)
    assert first["revision"] == 2
    second = await gateway.run("rules.rulesets.upsert", {**arguments, "rule_ref": "second"}, "second", claim, case.config)
    assert second["revision"] == 3
    assert await gateway.run("rules.rulesets.upsert", arguments, "first", claim, case.config) == first
    with pytest.raises(DomainError) as target:
        await gateway.run("rules.create_policy", {"name": "不允许漂移", "scenario": new_id()}, "unbound-create", claim, case.config)
    assert target.value.code == "POLICY_CONTEXT_MISMATCH"
    async with case.database.sessions() as session:
        service = RuleService(session, case.settings)
        current = await service.get(change_id, case.actor)
        await service.save(change_id, SaveChangeCommand(expected_revision=3, bundle=current.bundle), case.actor)
    with pytest.raises(DomainError) as drift:
        await gateway.run("rules.rulesets.get", {"rule_ref": "first"}, "after-external-edit", claim, case.config)
    assert drift.value.code == "REVISION_CONFLICT"
    with pytest.raises(DomainError) as stale:
        await gateway.run("rules.rulesets.upsert", arguments, "first", replace(claim,
            context=replace(claim.context, attempt_token="expired")), case.config)
    assert stale.value.code == "STALE_ATTEMPT"


async def test_tenant_default_policy_need_not_be_a_history_id(policy_tool_case):
    case = policy_tool_case
    policy_id, _ = await case.draft()
    updated = AgentConfig.model_validate(case.claim.bundle["config"])
    updated.basic.default_policy_id = policy_id
    assert not updated.permissions.policy_ids
    async with case.database.sessions() as session:
        profiles = AgentProfileService(session, case.settings)
        await profiles.update(str(case.claim.bundle["profile_id"]), UpdateAgentCommand(
            expected_revision=1, config=updated,
        ), case.actor)
        published = await profiles.publish(str(case.claim.bundle["profile_id"]), 2, case.actor)
        assert published["active_revision"] == 2


class NewPolicyComponentModel(ScriptedModel):
    """只替换模型传输，从真实ToolMessage读取新ID再维护组件，不预设业务返回。"""

    scenario: str

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        replies = {message.tool_call_id: json.loads(str(message.content)) for message in messages if isinstance(message, ToolMessage)}
        arguments: JsonObject
        if "new-policy" not in replies:
            name, call_id = "rules_create_policy", "new-policy"
            arguments = {"name": "SDK新策略", "scenario": self.scenario}
        elif "new-draft" not in replies:
            name, call_id = "rules_create_draft", "new-draft"
            arguments = {"policy_id": str(replies["new-policy"]["id"]), "bundle": {"schema_version": 2}}
        elif "upsert-rule" not in replies:
            name, call_id = "rules_rulesets_upsert", "upsert-rule"
            arguments = {"change_id": str(replies["new-draft"]["id"]), "expected_revision": 1,
                         "rule_ref": "draft", "content": {"nodes": []}}
        elif "read-rule" not in replies:
            name, call_id = "rules_rulesets_get", "read-rule"
            arguments = {"change_id": str(replies["new-draft"]["id"]), "rule_ref": "draft"}
        else:
            assert replies["read-rule"]["revision"] == 2
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已创建并保存规则草稿，尚未发布"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="",
            tool_calls=[{"name": name, "args": arguments, "id": call_id}]))])


async def test_sdk_factory_executes_new_policy_and_component_chain(policy_tool_case):
    case = policy_tool_case
    config = case.config.model_copy(deep=True)
    config.tools.builtin = ["rules.create_policy", "rules.create_draft", "rules.rulesets.upsert", "rules.rulesets.get"]
    parent = await accepted_agent_run((case.database, case.settings, case.actor), config, scenario="sdk-components")
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=case.settings.database_url)).open()
    try:
        model = NewPolicyComponentModel(scenario=new_id())
        await AgentWorker(case.database, case.settings, case.runtime, persistence, model_override=model).execute(parent.uid)
        output = await ConversationService(case.database, case.settings).get_run(parent.uid, case.actor)
        assert output["status"] == "SUCCEEDED", output
        assert {"rules_create_policy", "rules_rulesets_upsert", "rules_rulesets_get"}.issubset(model.shown_tools)
        async with case.database.sessions() as session:
            receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
            assert len(receipts) == 4
            policy = await session.scalar(select(Policy).where(Policy.tenant_id == case.actor.tenant_id, Policy.scenario == model.scenario))
            assert policy is not None and policy.active_version is None
    finally:
        await persistence.close()
