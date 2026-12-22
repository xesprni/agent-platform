"""真实 SDK/ORM 验证固定目标拒绝、后续修正及已有回执/执行后边界。"""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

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
from agent_platform.modules.agents.models import AgentEvent, AgentRun, AgentToolReceipt
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError

pytestmark = pytest.mark.integration


async def test_bound_published_create_draft_rejection_reaches_next_model(environment):
    """复现 e5f 的真实状态：发布候选不新增草稿，模型收到指引后正常回答。"""
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        revision = RevisionCommand(expected_revision=1)
        await rules.check(change_id, revision, actor)
        await rules.submit_review(change_id, revision, actor)
        await rules.approve(change_id, revision, actor)
        await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), actor)
        candidate = await rules.get(change_id, actor)
        policy = await rules.get_policy_by_id(candidate.policy_id, actor)
        original = (candidate.bundle, candidate.content_digest, candidate.revision)
    model = CorrectingModel(
        batches=[
            [tool("rules_create_draft", "create", policy_id=policy.uid, base_version=1, bundle={})],
            [tool("rules_get", "explain")],
        ], expected_errors={"create": "POLICY_CONTEXT_MISMATCH"},
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 3
    feedback = json.loads(str(model.seen["create"].content))["error"]
    assert "未创建草稿" in feedback["next_action"] and "对应会话" in feedback["next_action"]
    assert "请编辑该候选" not in feedback["message"]
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        assert candidate.status == ChangeStatus.PUBLISHED
        assert (candidate.bundle, candidate.content_digest, candidate.revision) == original
        assert await session.scalar(select(func.count()).select_from(Change).where(Change.policy_id == policy.id)) == 1
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert run.inputs["policy_context"]["change_id"] == change_id
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run.id))).all()
        assert [row.tool_call_id for row in receipts] == ["explain"]
        extension = await session.scalar(select(AgentRun).where(AgentRun.run_id == run.id))
        assert extension.tool_calls == 2
        completed = (await session.scalars(select(AgentEvent.payload).where(
            AgentEvent.run_id == run.id, AgentEvent.type == "tool.completed"))).all()
        assert next(item for item in completed if item["tool_call_id"] == "create")["status"] == "error"


async def test_wrong_bound_targets_continue_without_repeating_successful_writes(environment):
    """规则读取/目录/组件/模拟的错候选仍拒绝，前序成功不重做。"""
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        candidate = await rules.get(change_id, actor)
        policy = await rules.get_policy_by_id(candidate.policy_id, actor)
        other = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle(2)), actor)
    rejected = [
        tool("rules_get", "wrong-read", policy_id=policy.uid, change_id=other.uid),
        tool("rules_list_drafts", "wrong-directory", policy_id=policy.uid, change_id=other.uid),
        tool("rules_rulesets_get", "wrong-component", change_id=other.uid, rule_ref="none"),
        tool("rules_simulate", "wrong-simulation", change_id=other.uid, expected_revision=1,
             business_id="must-not-start", inputs={}),
    ]
    model = CorrectingModel(batches=[
        [tool("rules_patch_draft", "before", actions=[{"action": "set_input_schema", "value": {"title": "保留前序"}}])],
        rejected,
        [tool("rules_patch_draft", "after", actions=[{"action": "set_output_schema", "value": {"title": "修正后"}}])],
    ], expected_errors={call["id"]: "POLICY_CONTEXT_MISMATCH" for call in rejected})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        current = await RuleService(session, settings).get(change_id, actor)
        assert current.revision == 3 and current.bundle["input_schema"]["title"] == "保留前序"
        assert (await RuleService(session, settings).get(other.uid, actor)).revision == 1
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))).all()
        assert {row.tool_call_id for row in receipts} == {"before", "after"}
        assert await session.scalar(select(func.count()).select_from(Run).where(
            Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION")) == 0


async def test_rule_receipt_context_revalidation_stays_fatal(environment):
    """已有成功回执的同码上下文变化不能伪装为一次未执行的新输入。"""
    database, settings, runtime, _, actor = environment
    _, accepted, change_id = await setup_case(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    config = AgentConfig.model_validate(claim.bundle["config"])
    policy_id = claim.inputs["policy_context"]["policy_id"]
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    arguments = {"policy_id": policy_id, "change_id": change_id}
    saved = await gateway.run("rules.get", arguments, "original", claim, config)
    altered = replace(claim, inputs={**claim.inputs, "policy_context": {
        "policy_id": policy_id, "change_id": new_id(), "expected_revision": 1,
    }})
    with pytest.raises(DomainError) as error:
        await gateway.run("rules.get", arguments, "original", altered, config)
    assert error.value.code == "POLICY_CONTEXT_MISMATCH"
    assert not isinstance(error.value, InputRejectedError)
    assert RecoverableToolErrors.message(error.value, name="rules_get", tool_call_id="original") is None
    async with database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id, AgentToolReceipt.tool_call_id == "original"))
        assert receipt.result == saved
        assert (await RuleService(session, settings).get(change_id, actor)).revision == 1


async def test_history_lookup_rejections_reach_next_model(environment, history_gateway_case):
    """实际历史查询来源拒绝经SDK反馈；只传输模型结果使用确定性替身。"""
    _, _, runtime, persistence, _ = environment
    case = history_gateway_case
    parent = await accepted_agent_run((case.database, case.settings, case.actor), case.config, scenario="history-feedback")
    model = CorrectingModel(batches=[[
        tool("history_trace", "missing-sample", **{**case.arguments, "run_id": new_id()}),
        tool("history_report", "missing-report", **{**case.arguments, "replay_run_ids": [new_id()]}),
    ], [tool("history_list", "corrected", **case.arguments)]], expected_errors={
        "missing-sample": "HISTORY_SAMPLE_NOT_FOUND", "missing-report": "HISTORY_REPORT_NOT_FOUND",
    })
    await AgentWorker(case.database, case.settings, runtime, persistence, model_override=model).execute(parent.uid)
    result = await ConversationService(case.database, case.settings).get_run(parent.uid, case.actor)
    assert result["status"] == "SUCCEEDED", result
    assert model.requests_seen == 3
    async with case.database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert {row.tool_call_id for row in receipts} == {"corrected"}


async def test_history_context_rejection_is_initial_only(history_gateway_case, monkeypatch):
    """初次错目标可反馈，已有PENDING子回放的同码复验保持停止。"""
    case = history_gateway_case
    gateway = case.gateway()
    context = {"policy_id": case.policy_id, "change_id": new_id(), "expected_revision": 1}
    altered = replace(case.claim, inputs={**case.claim.inputs, "policy_context": context})
    arguments = replay_arguments(case)
    with pytest.raises(InputRejectedError) as initial:
        await gateway.run("history.replay", arguments, "initial", altered, case.config)
    assert initial.value.code == "POLICY_CONTEXT_MISMATCH"
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id)) == 0

    async def pause_after_accept(run_id, actor):
        raise DomainError("TEST_PAUSE", "已接受后中断")

    monkeypatch.setattr(gateway.replay, "execute", pause_after_accept)
    with pytest.raises(DomainError, match="已接受后"):
        await gateway.run("history.replay", arguments, "pending", case.claim, case.config)
    with pytest.raises(DomainError) as resumed:
        await gateway.run("history.replay", arguments, "pending", altered, case.config)
    assert resumed.value.code == "POLICY_CONTEXT_MISMATCH" and not isinstance(resumed.value, InputRejectedError)
    async with case.database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id))).all()
        assert len(receipts) == 1 and receipts[0].result["receipt_status"] == "PENDING"


async def test_history_late_context_rejection_preserves_completed_child(history_gateway_case, monkeypatch):
    """回放已执行后上下文复验即使无可交付回执也不能反馈“未执行”。"""
    case = history_gateway_case
    gateway = case.gateway()
    original = gateway.replay.execute
    inputs = dict(case.claim.inputs)
    claim = replace(case.claim, inputs=inputs)

    async def change_context_after_execution(run_id, actor):
        result = await original(run_id, actor)
        inputs["policy_context"] = {"policy_id": case.policy_id, "change_id": new_id(), "expected_revision": 1}
        return result

    monkeypatch.setattr(gateway.replay, "execute", change_context_after_execution)
    with pytest.raises(DomainError) as failed:
        await gateway.run("history.replay", replay_arguments(case), "late", claim, case.config)
    assert failed.value.code == "POLICY_CONTEXT_MISMATCH" and not isinstance(failed.value, InputRejectedError)
    async with case.database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == claim.internal_id, AgentToolReceipt.tool_call_id == "late"))
        assert receipt.result["receipt_status"] == "PENDING"
        child = await session.scalar(select(Run).where(Run.uid == receipt.result["run_id"]))
        assert child.status == "SUCCEEDED"


async def test_missing_fixed_candidate_is_not_a_replaceable_input(environment):
    """合成固定引用损坏但实际查询真实ORM，不提示模型替换已绑定候选。"""
    database, settings, runtime, _, _ = environment
    _, accepted, _ = await setup_case(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim is not None
    context = {**claim.inputs["policy_context"], "change_id": new_id()}
    altered = replace(claim, inputs={**claim.inputs, "policy_context": context})
    with pytest.raises(DomainError) as error:
        await RuleToolGateway(database, settings, runtime.policy_runner).run(
            "rules.diff", {}, "missing-fixed", altered, AgentConfig.model_validate(claim.bundle["config"]))
    assert error.value.code == "NOT_FOUND" and not isinstance(error.value, InputRejectedError)
    assert RecoverableToolErrors.message(error.value, name="rules_diff", tool_call_id="missing-fixed") is None


@pytest.mark.parametrize("reason", ["bound-candidate", "window"])
async def test_report_wrong_selection_is_feedback_without_new_report(history_gateway_case, reason):
    """已有回放事实保持不变；新报告的候选与时间选择拒绝可修正。"""
    case = history_gateway_case
    gateway = case.gateway()
    replay = await gateway.run("history.replay", replay_arguments(case), "source-replay", case.claim, case.config)
    arguments = {**case.arguments, "replay_run_ids": [replay["run_id"]]}
    claim = case.claim
    if reason == "bound-candidate":
        claim = replace(claim, inputs={**claim.inputs, "policy_context": {
            "policy_id": case.policy_id, "change_id": new_id(), "expected_revision": 1,
        }})
        code = "POLICY_CONTEXT_MISMATCH"
    else:
        now = datetime.now(UTC)
        arguments["window"] = {"start": (now - timedelta(days=1)).isoformat(), "end": (now - timedelta(hours=1)).isoformat()}
        code = "HISTORY_SAMPLE_NOT_FOUND"
    with pytest.raises(InputRejectedError) as rejected:
        await gateway.run("history.report", arguments, "report", claim, case.config)
    assert rejected.value.code == code
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(HistoryAnalysisReport).where(
            HistoryAnalysisReport.tenant_id == case.actor.tenant_id)) == 0
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == claim.internal_id))).all()
        assert [row.tool_call_id for row in receipts] == ["source-replay"]
        assert receipts[0].result == replay
