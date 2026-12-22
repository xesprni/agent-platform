"""规则与历史的真实业务前置拒绝，不以手工抛异常代替来源校验。"""

import json
from dataclasses import replace

import pytest
from agent_run_fixtures import accepted_agent_run
from sqlalchemy import func, select
from test_agent_history_tools import history_gateway_case as history_gateway_case
from test_agent_history_tools import replay_arguments
from test_agent_input_recovery import CorrectingModel, setup_case, tool
from test_agent_policy_context import bundle
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.checks import CheckRequirements, FixedSample
from agent_platform.modules.changes.models import Change, ChangeStatus, Publication
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    RevisionCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.shared.contracts import DomainError, InputRejectedError

pytestmark = pytest.mark.integration


async def test_stale_check_evidence_is_corrected_in_same_run(environment):
    """同一候选内容未变也必须拒绝旧修订证据；模型能在原运行内换用确切证据。"""
    database, settings, runtime, persistence, actor = environment
    sample = FixedSample(
        id="score", inputs={"business_id": "check-evidence"}, expected_result={"score": 1}
    )
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(
                name="证据纠错", scenario=new_id(),
                check_requirements=CheckRequirements(fixed_samples_required=True, fixed_samples=[sample]),
            ),
            actor,
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        original = SimulationTarget(
            id=change.uid, policy_id=policy.uid, revision=change.revision, bundle=change.bundle
        )
    simulation = SimulationService(database, settings, runtime.policy_runner)
    stale = await simulation.evaluate(original, {}, actor, business_id="check-evidence")
    async with database.sessions() as session:
        saved = await RuleService(session, settings).save(
            original.id, SaveChangeCommand(expected_revision=original.revision, bundle=original.bundle), actor
        )
        current = replace(original, revision=saved.revision, bundle=saved.bundle)
    valid = await simulation.evaluate(current, {}, actor, business_id="check-evidence")

    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.check", "rules.get"]),
        permissions=ResourcePermissions(policy_ids=[policy.uid]),
    )
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = 500000
    parent = await accepted_agent_run((database, settings, actor), config, scenario="check-evidence")
    target = {"change_id": current.id, "expected_revision": current.revision}
    corrected = {sample.id: valid["run_id"]}
    model = CorrectingModel(
        batches=[
            [tool("rules_check", "stale", **target, fixed_sample_runs={sample.id: stale["run_id"]})],
            [tool("rules_get", "inspect", policy_id=policy.uid, change_id=current.id)],
            [tool("rules_check", "corrected", **target, fixed_sample_runs=corrected)],
        ],
        expected_errors={"stale": "CHECK_EVIDENCE_MISMATCH"},
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(parent.uid)

    result = await ConversationService(database, settings).get_run(parent.uid, actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 4
    feedback = json.loads(model.seen["stale"].content)["error"]
    assert "revision" in feedback["next_action"] and "run_id" in feedback["next_action"]
    assert json.loads(model.seen["inspect"].content)["change"]["check_report"] is None
    async with database.sessions() as session:
        report = (await RuleService(session, settings).get(current.id, actor)).check_report
        assert report is not None and report["passed"] and report["revision"] == current.revision
        assert report["evidence"]["fixed_sample_runs"] == corrected
        receipts = await session.scalars(
            select(AgentToolReceipt.tool_call_id).where(AgentToolReceipt.run_id == parent.id)
        )
        assert set(receipts) == {"inspect", "corrected"}


async def test_create_baseline_and_lookup_rejections_continue_in_real_sdk(environment):
    """无绑定会话可纠正创建基线和缺失目标；只创建一次新草稿。"""
    database, settings, runtime, persistence, actor = environment
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="前置条件纠错", scenario=new_id()), actor)
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.create_draft", "rules.get", "rules.list_versions"]),
        permissions=ResourcePermissions(policy_scope="tenant"),
    )
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = 500000
    parent = await accepted_agent_run((database, settings, actor), config, scenario="rule-precondition")
    model = CorrectingModel(batches=[[
        tool("rules_create_draft", "wrong-base", policy_id=policy.uid, base_version=1, bundle=bundle()),
        tool("rules_get", "missing-candidate", policy_id=policy.uid, change_id=new_id()),
        tool("rules_list_versions", "missing-policy", policy_id=new_id()),
        tool("rules_get", "missing-version", policy_id=policy.uid, version=99),
        tool("rules_get", "unknown-policy", policy_id=new_id()),
    ], [tool("rules_create_draft", "created", policy_id=policy.uid, bundle=bundle())]], expected_errors={
        "wrong-base": "BASE_VERSION_CONFLICT", "missing-candidate": "NOT_FOUND", "missing-policy": "NOT_FOUND",
        "missing-version": "VERSION_NOT_FOUND", "unknown-policy": "POLICY_NOT_FOUND",
    })
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(parent.uid)
    result = await ConversationService(database, settings).get_run(parent.uid, actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 3
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Change).where(Change.policy_id == policy.id)) == 1
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert {row.tool_call_id for row in receipts} == {"created"}


async def test_publish_without_real_approval_is_feedback_without_publication(environment):
    """工具层仍检查真实审核；SDK人工中断由既有独立用例验证，不能在此伪造批准。"""
    database, settings, runtime, _, actor = environment
    _, accepted, change_id = await setup_case(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        await rules.check(change_id, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(change_id, RevisionCommand(expected_revision=1), actor)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    with pytest.raises(InputRejectedError) as rejected:
        await gateway.run("rules.publish", {}, "not-approved", claim, AgentConfig.model_validate(claim.bundle["config"]))
    assert rejected.value.code == "APPROVAL_REQUIRED" and rejected.value.status_code == 409
    feedback = RecoverableToolErrors.message(rejected.value, name="rules_publish", tool_call_id="not-approved")
    assert feedback is not None and "真实人工审核" in feedback.content
    async with database.sessions() as session:
        change = await RuleService(session, settings).get(change_id, actor)
        assert change.status == ChangeStatus.IN_REVIEW and change.revision == 1
        assert await session.scalar(select(func.count()).select_from(Publication).where(Publication.policy_id == change.policy_id)) == 0
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id)) == 0


async def test_rollback_missing_version_is_feedback_without_changing_pointer(environment):
    database, settings, runtime, _, actor = environment
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="回退不存在版本", scenario=new_id()), actor)
    config = AgentConfig(tools=ScopedToolOptions(builtin=["rules.rollback"]),
                         permissions=ResourcePermissions(policy_ids=[policy.uid]))
    parent = await accepted_agent_run((database, settings, actor), config, scenario="rollback-missing")
    claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    with pytest.raises(InputRejectedError) as rejected:
        await RuleToolGateway(database, settings, runtime.policy_runner).run("rules.rollback", {
            "policy_id": policy.uid, "target_version": 9, "expected_version": 1, "reason": "测试未发生回退",
        }, "rollback", claim, AgentConfig.model_validate(claim.bundle["config"]))
    assert rejected.value.code == "NOT_FOUND"
    assert "未回退" in rejected.value.correction
    async with database.sessions() as session:
        assert (await RuleService(session, settings).get_policy(policy.uid, actor)).active_version is None
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id)) == 0


@pytest.mark.parametrize("failure,code", [
    ("not-terminal", "REPLAY_SOURCE_NOT_TERMINAL"),
    ("wrong-policy", "REPLAY_POLICY_MISMATCH"),
    ("archived", "CHANGE_ARCHIVED"),
])
async def test_replay_precondition_refusal_creates_no_child(history_gateway_case, failure, code):
    """未完成/归档状态是合成ORM事实，拒绝来自正式ReplayService接受路径。"""
    case = history_gateway_case
    arguments = replay_arguments(case)
    async with case.database.sessions() as session:
        if failure == "not-terminal":
            source = await session.scalar(select(Run).where(Run.uid == case.source_id))
            source.status = RunStatus.RUNNING
            await session.commit()
        elif failure == "archived":
            candidate = await RuleService(session, case.settings).get(case.candidate_id, case.actor)
            candidate.status = ChangeStatus.ARCHIVED
            await session.commit()
        else:
            rules = RuleService(session, case.settings)
            policy = await rules.create_policy(CreatePolicyCommand(name="别的策略", scenario=new_id()), case.actor)
            candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), case.actor)
            arguments.update(candidate_change_id=candidate.uid, expected_candidate_digest=candidate.content_digest)
    with pytest.raises(InputRejectedError) as rejected:
        await case.gateway().run("history.replay", arguments, "rejected", case.claim, case.config)
    assert rejected.value.code == code
    assert RecoverableToolErrors.message(rejected.value, name="history_replay", tool_call_id="rejected") is not None
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Run).where(
            Run.tenant_id == case.actor.tenant_id, Run.kind == "REPLAY")) == 0
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id)) == 0


def test_unclassified_same_codes_are_not_globally_recoverable():
    """同码来自未证明阶段的错误必须停止，不能通过统一码白名单扩大恢复。"""
    for code in ("POLICY_CONTEXT_MISMATCH", "NOT_FOUND", "BASE_VERSION_CONFLICT", "APPROVAL_REQUIRED",
                 "REPLAY_SOURCE_NOT_TERMINAL", "REPLAY_POLICY_MISMATCH", "CHANGE_ARCHIVED"):
        assert RecoverableToolErrors.message(DomainError(code, "未证明阶段", 409), name="tool", tool_call_id="test") is None


@pytest.mark.parametrize("failure,code", [("fixed-policy", "POLICY_NOT_FOUND"), ("active-version", "VERSION_NOT_FOUND")])
async def test_missing_fixed_policy_or_implicit_active_version_still_stops(environment, failure, code):
    """固定策略引用/生效指针损坏与模型显式选错ID使用同码但不能恢复。"""
    database, settings, runtime, _, actor = environment
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="固定引用完整性", scenario=new_id()), actor)
        if failure == "active-version":
            # 合成损坏指针；不删除既有业务或版本，查询真实不存在的版本行。
            policy.active_version = 99
            await session.commit()
    config = AgentConfig(tools=ScopedToolOptions(builtin=["rules.get"]),
                         permissions=ResourcePermissions(policy_scope="tenant"))
    parent = await accepted_agent_run((database, settings, actor), config, scenario="fixed-integrity")
    claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
    assert claim is not None
    arguments = {"policy_id": policy.uid}
    if failure == "fixed-policy":
        # 模拟受信固定策略引用损坏；不会由模型输入建立这种上下文。
        claim = replace(claim, inputs={**claim.inputs, "policy_context": {"policy_id": new_id()}})
        arguments = {}
    with pytest.raises(DomainError) as rejected:
        await RuleToolGateway(database, settings, runtime.policy_runner).run(
            "rules.get", arguments, "fixed-missing", claim, AgentConfig.model_validate(claim.bundle["config"]))
    assert rejected.value.code == code and not isinstance(rejected.value, InputRejectedError)
    assert RecoverableToolErrors.message(rejected.value, name="rules_get", tool_call_id="fixed-missing") is None


@pytest.mark.parametrize("fixed", [False, True])
async def test_replay_missing_candidate_input_differs_from_fixed_reference(history_gateway_case, fixed):
    """同一次真实不存在查询：模型自由选择可反馈，固定绑定引用损坏保持停止。"""
    case = history_gateway_case
    missing = new_id()
    arguments = {**replay_arguments(case), "candidate_change_id": missing}
    claim = case.claim
    if fixed:
        claim = replace(claim, inputs={**claim.inputs, "policy_context": {
            "policy_id": case.policy_id, "change_id": missing, "expected_revision": 1,
        }})
    with pytest.raises(DomainError) as rejected:
        await case.gateway().run("history.replay", arguments, "missing-candidate", claim, case.config)
    assert rejected.value.code == "NOT_FOUND"
    assert isinstance(rejected.value, InputRejectedError) is (not fixed)
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Run).where(
            Run.tenant_id == case.actor.tenant_id, Run.kind == "REPLAY")) == 0
