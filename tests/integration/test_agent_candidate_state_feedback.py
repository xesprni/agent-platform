"""真实 SDK/ORM 验证只读候选拒绝后继续说明，不变更发布/归档事实。

模型传输使用确定性替身；发布状态经正式检查/审核/发布服务建立。
归档状态是 ORM 合成的历史兼容夹具，不代表本测试执行了归档业务流程。
"""

import json
from copy import deepcopy

import pytest
from sqlalchemy import func, select
from test_agent_input_recovery import CorrectingModel, setup_case, tool
from test_agent_policy_context import bundle
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentEvent, AgentToolReceipt
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Change, ChangeStatus, Publication
from agent_platform.modules.changes.schemas import PublishCommand, RevisionCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.models import PolicyVersion
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError, InputRejectedError

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "state,code",
    [
        (ChangeStatus.PUBLISHED, "CHANGE_PUBLISHED"),
        (ChangeStatus.ARCHIVED, "CHANGE_ARCHIVED"),
    ],
)
async def test_readonly_candidate_tools_report_rejection_and_model_continues(
    environment, state: ChangeStatus, code: str
) -> None:
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        if state == ChangeStatus.PUBLISHED:
            revision = RevisionCommand(expected_revision=1)
            await rules.check(change_id, revision, actor)
            await rules.submit_review(change_id, revision, actor)
            await rules.approve(change_id, revision, actor)
            await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), actor)
        else:
            # 当前无归档入口；仅为真实 ORM 读取准备历史兼容状态。
            candidate = await rules.get(change_id, actor, lock=True)
            candidate.status = ChangeStatus.ARCHIVED
            await session.commit()
        candidate = await rules.get(change_id, actor)
        with pytest.raises(InputRejectedError) as refused:
            rules.assert_revision(candidate, 1)
        assert refused.value.code == code and refused.value.status_code == 409
        # 相同公开码若来自未标记的其他阶段，仍不能靠字符串全局放行。
        assert (
            RecoverableToolErrors.message(
                DomainError(code, "来源未证明安全拒绝", 409),
                name="rules_patch_draft",
                tool_call_id="unclassified",
            )
            is None
        )
        original_bundle = deepcopy(candidate.bundle)
        original_digest = candidate.content_digest
        original_report = deepcopy(candidate.check_report)
        policy_id = candidate.policy_id
        original_active_version = (await rules.get_policy_by_id(policy_id, actor)).active_version
        original_audits = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.resource_id == change_id)
        )
        original_publications = await session.scalar(
            select(func.count()).select_from(Publication).where(Publication.policy_id == policy_id)
        )
        original_versions = (
            await session.execute(
                select(PolicyVersion.version, PolicyVersion.content_digest).where(
                    PolicyVersion.policy_id == policy_id
                )
            )
        ).all()
    rejected_calls = [
        tool(
            "rules_patch_draft",
            "patch",
            actions=[{"action": "set_input_schema", "value": {"title": "不得保存"}}],
        ),
        tool("rules_save_draft", "save", bundle=bundle(999)),
        tool("rules_check", "check"),
        tool("rules_submit_review", "submit"),
        tool("rules_simulate", "simulate", business_id="must-not-start", inputs={}),
    ]
    model = CorrectingModel(
        batches=[rejected_calls, [tool("rules_get", "read-after-rejection")]],
        expected_errors={call["id"]: code for call in rejected_calls},
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        accepted["id"]
    )
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert result["writer_stopped"] is True
    assert model.requests_seen == 3
    for call in rejected_calls:
        error = json.loads(str(model.seen[call["id"]].content))["error"]
        assert error["code"] == code and error["recoverable"] is True
        assert "创建或选择可编辑草稿后开启对应会话" in error["next_action"]
        assert "不要原样重试、自动切换" in error["next_action"]
    assert model.seen["read-after-rejection"].status == "success"
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        candidate = await rules.get(change_id, actor)
        assert candidate.status == state and candidate.revision == 1
        assert candidate.bundle == original_bundle and candidate.content_digest == original_digest
        assert candidate.check_report == original_report
        assert (
            await rules.get_policy_by_id(policy_id, actor)
        ).active_version == original_active_version
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(AuditRecord.resource_id == change_id)
            )
            == original_audits
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Publication)
                .where(Publication.policy_id == policy_id)
            )
            == original_publications
        )
        assert (
            await session.execute(
                select(PolicyVersion.version, PolicyVersion.content_digest).where(
                    PolicyVersion.policy_id == policy_id
                )
            )
        ).all() == original_versions
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        receipts = (
            await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))
        ).all()
        assert {receipt.tool_call_id for receipt in receipts} == {"read-after-rejection"}
        errors = (
            await session.scalars(
                select(AgentEvent).where(
                    AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"
                )
            )
        ).all()
        assert sum(event.payload.get("status") == "error" for event in errors) == len(
            rejected_calls
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(Run)
                .where(Run.tenant_id == actor.tenant_id, Run.mode == "AGENT_SIMULATION")
            )
            == 0
        )


@pytest.mark.parametrize("state", [ChangeStatus.PUBLISHED, ChangeStatus.ARCHIVED])
async def test_real_revision_conflict_precedes_readonly_state_and_still_stops(
    environment, state: ChangeStatus
) -> None:
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, change_id = await setup_case(environment)
    async with database.sessions.begin() as session:
        # 模拟接受后另一编辑推进修订；绑定仍为原来的 r1。
        candidate = await session.scalar(select(Change).where(Change.uid == change_id))
        assert candidate is not None
        candidate.revision = 2
        candidate.status = state
    model = CorrectingModel(
        batches=[
            [
                tool(
                    "rules_patch_draft",
                    "external-conflict",
                    actions=[{"action": "set_input_schema", "value": {"title": "不得覆盖"}}],
                )
            ]
        ]
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        accepted["id"]
    )
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "REVISION_CONFLICT"
    assert model.requests_seen == 1
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).get(change_id, actor)
        with pytest.raises(DomainError) as rejected:
            RuleService.assert_revision(candidate, 1)
        assert not isinstance(rejected.value, InputRejectedError)
        assert (
            RecoverableToolErrors.message(
                rejected.value, name="rules_patch_draft", tool_call_id="external-conflict"
            )
            is None
        )
        assert candidate.revision == 2 and candidate.status == state
        assert "不得覆盖" not in json.dumps(candidate.bundle, ensure_ascii=False)
