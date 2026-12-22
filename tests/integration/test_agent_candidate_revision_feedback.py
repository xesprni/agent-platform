"""真实SDK与ORM验证同批候选写入的旧修订反馈；模型传输使用确定性替身。"""

import json
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select
from test_agent_policy_context import bundle
from test_agent_worker import ScriptedModel
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentRun, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentPolicyContext,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ResourcePermissions,
    ScopedToolOptions,
    SendMessageCommand,
)
from agent_platform.modules.agents.tools.revision_errors import CandidateRevisionArgumentMismatch
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class BatchCandidateWritesModel(ScriptedModel):
    """首次同时写两个规则集；第二次读候选，随后仅补做被明确拒绝的写入。"""

    requests_seen: int = 0
    recoverable_codes: list[str] = []

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.requests_seen += 1
        received = {message.tool_call_id: message for message in messages if isinstance(message, ToolMessage)}
        if not received:
            calls = [{"name": "rules_rulesets_upsert", "id": name, "args": {
                "rule_ref": name, "content": {"nodes": []}, "expected_revision": 1,
            }} for name in ("first", "second")]
        elif "refresh" not in received:
            assert received["first"].status == "success"
            error = received["second"]
            assert error.status == "error"
            payload = json.loads(str(error.content))["error"]
            assert payload["recoverable"] is True
            assert "先读取当前绑定候选" in payload["next_action"]
            self.recoverable_codes.append(payload["code"])
            calls = [{"name": "rules_get", "id": "refresh", "args": {}}]
        elif "remaining" not in received:
            candidate = json.loads(str(received["refresh"].content))["change"]
            assert candidate["revision"] == 2
            assert "first" in candidate["bundle"]["rules"] and "second" not in candidate["bundle"]["rules"]
            calls = [{"name": "rules_rulesets_upsert", "id": "remaining", "args": {
                "rule_ref": "second", "content": {"nodes": []}, "expected_revision": candidate["revision"],
            }}]
        else:
            assert received["remaining"].status == "success"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已保留先前修改并完成剩余规则"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=calls))])


async def setup_revision_case(environment, *, bound=True, preexisting_edit=False):
    """只在随机测试租户创建纯计算候选、模型配置和会话，不访问业务数据源。"""
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="同批修订纠错", scenario=new_id()), actor)
        candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        if preexisting_edit:
            candidate = await rules.save(candidate.uid, SaveChangeCommand(expected_revision=1, bundle=bundle(2)), actor)
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="同批修订模型替身", base_url="https://model.invalid/v1", model_ids=["fake"],
            credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=True, structured_output=False, temperature=False, top_p=False)), actor)
        config = AgentConfig(
            model=RequestModelSelection(connection_id=model["id"], model_id="fake"),
            tools=ScopedToolOptions(builtin=["rules.get", "rules.rulesets.upsert"]),
            permissions=ResourcePermissions(policy_ids=[policy.uid]))
        config.execution.max_tokens = 200000
        config.memory.context_token_budget = 128000
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="同批修订纠错", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    context = AgentPolicyContext(policy_id=policy.uid, change_id=candidate.uid, expected_revision=candidate.revision)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"], policy_context=context if bound else None), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="添加两个规则集", idempotency_key=new_id()), actor)
    return conversations, accepted, config, policy.uid, candidate.uid


async def test_same_batch_old_revision_feedback_preserves_success_and_continues(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, _, _, change_id = await setup_revision_case(environment)
    model = BatchCandidateWritesModel()
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "SUCCEEDED", run
    assert model.requests_seen == 4 and model.recoverable_codes == ["REVISION_CONFLICT"]
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 3 and set(candidate.bundle["rules"]) == {"first", "second"}
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        extension = await session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
        assert extension.model_calls == 4 and extension.tool_calls == 4
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))).all()
        assert {receipt.tool_call_id for receipt in receipts} == {"first", "refresh", "remaining"}
        events = (await session.scalars(select(AgentEvent).where(AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"))).all()
        rejected = next(event for event in events if event.payload["tool_call_id"] == "second")
        assert rejected.payload["status"] == "error"


async def test_future_external_and_fence_errors_stop_but_wrong_context_is_feedback(environment):
    database, settings, runtime, _, actor = environment
    _, accepted, config, policy_id, change_id = await setup_revision_case(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    arguments = {"rule_ref": "first", "content": {"nodes": []}, "expected_revision": 1}
    first = await gateway.run("rules.rulesets.upsert", arguments, "first", claim, config)
    assert first["revision"] == 2
    with pytest.raises(CandidateRevisionArgumentMismatch):
        await gateway.run("rules.rulesets.upsert", {**arguments, "rule_ref": "second"}, "old", claim, config)
    with pytest.raises(DomainError) as future:
        await gateway.run("rules.rulesets.upsert", {**arguments, "expected_revision": 999}, "future", claim, config)
    assert future.value.code == "REVISION_CONFLICT"
    assert RecoverableToolErrors.message(future.value, name="tool", tool_call_id="future") is None
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        other = await rules.create(policy_id, CreateChangeCommand(bundle=bundle()), actor)
    with pytest.raises(DomainError) as scope:
        await gateway.run("rules.rulesets.upsert", {**arguments, "change_id": other.uid}, "scope", claim, config)
    assert scope.value.code == "POLICY_CONTEXT_MISMATCH"
    assert RecoverableToolErrors.message(scope.value, name="tool", tool_call_id="scope") is not None
    with pytest.raises(DomainError) as stale:
        await gateway.run("rules.rulesets.upsert", arguments, "fenced", replace(claim,
            context=replace(claim.context, attempt_token="expired")), config)
    assert stale.value.code == "STALE_ATTEMPT"
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        current = await rules.get(change_id, actor)
        await rules.save(change_id, SaveChangeCommand(expected_revision=2, bundle=current.bundle), actor)
    with pytest.raises(DomainError) as external:
        await gateway.run("rules.rulesets.upsert", {**arguments, "expected_revision": 2}, "external", claim, config)
    assert external.value.code == "REVISION_CONFLICT"
    assert RecoverableToolErrors.message(external.value, name="tool", tool_call_id="external") is None
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 3 and set(candidate.bundle["rules"]) == {"first"}
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id))).all()
        assert [receipt.tool_call_id for receipt in receipts] == ["first"]


async def test_unbound_candidate_cas_stays_fatal_without_trusted_context(environment):
    database, settings, runtime, _, _ = environment
    _, accepted, config, _, change_id = await setup_revision_case(environment, bound=False)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    arguments = {"change_id": change_id, "rule_ref": "first", "content": {"nodes": []}, "expected_revision": 1}
    await gateway.run("rules.rulesets.upsert", arguments, "first", claim, config)
    with pytest.raises(DomainError) as conflict:
        await gateway.run("rules.rulesets.upsert", {**arguments, "rule_ref": "second"}, "second", claim, config)
    assert conflict.value.code == "REVISION_CONFLICT"
    assert RecoverableToolErrors.message(conflict.value, name="tool", tool_call_id="second") is None


async def test_bound_old_revision_without_own_committed_advance_stays_fatal(environment):
    database, settings, runtime, _, actor = environment
    _, accepted, config, _, change_id = await setup_revision_case(environment, preexisting_edit=True)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    with pytest.raises(DomainError) as conflict:
        await gateway.run("rules.rulesets.upsert", {
            "rule_ref": "first", "content": {"nodes": []}, "expected_revision": 1,
        }, "stale-without-proof", claim, config)
    assert conflict.value.code == "REVISION_CONFLICT"
    assert RecoverableToolErrors.message(conflict.value, name="tool", tool_call_id="stale-without-proof") is None
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.revision == 2 and not candidate.bundle.get("rules")
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id))).all()
        assert receipts == []
