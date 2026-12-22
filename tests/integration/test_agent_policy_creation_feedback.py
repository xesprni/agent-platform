"""真实SDK/ORM验证重复场景在写前反馈，已创建策略与租户边界保持不变。"""

import json

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select
from test_agent_input_recovery import CorrectingModel
from test_agent_worker import environment as environment

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.schemas import CreatePolicyCommand, DeletePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import InputRejectedError

pytestmark = pytest.mark.integration


async def test_duplicate_scenario_feedback_keeps_successful_create_and_sdk_continues(environment):
    database, settings, runtime, persistence, actor = environment
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.create_policy"]),
        permissions=ResourcePermissions(policy_scope="tenant"),
    )
    config.execution.max_tokens = 200000
    config.memory.context_token_budget = 128000
    parent = await accepted_agent_run((database, settings, actor), config, scenario="scenario-feedback")
    scenario, corrected = new_id(), new_id()
    model = CorrectingModel(batches=[
        [{"name": "rules_create_policy", "id": "created", "args": {"name": "先前成功", "scenario": scenario}}],
        [{"name": "rules_create_policy", "id": "duplicate", "args": {"name": "重复请求", "scenario": scenario}}],
        [{"name": "rules_create_policy", "id": "corrected", "args": {"name": "修正场景", "scenario": corrected}}],
    ], expected_errors={"duplicate": "POLICY_SCENARIO_CONFLICT"})
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(parent.uid)
    output = await ConversationService(database, settings).get_run(parent.uid, actor)
    assert output["status"] == "SUCCEEDED", output
    assert model.requests_seen == 4
    feedback = json.loads(str(model.seen["duplicate"].content))["error"]
    assert "尚未创建" in feedback["next_action"] and "不要重做" in feedback["next_action"]
    async with database.sessions() as session:
        policies = (await session.scalars(select(Policy).where(Policy.tenant_id == actor.tenant_id))).all()
        assert {(row.scenario, row.name) for row in policies} == {(scenario, "先前成功"), (corrected, "修正场景")}
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert {row.tool_call_id for row in receipts} == {"created", "corrected"}
        audits = await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == actor.tenant_id, AuditRecord.action == "policy.create"))
        assert audits == 2


@pytest.mark.parametrize("deleted", [False, True])
async def test_duplicate_scenario_checks_same_tenant_including_deleted_without_disclosing_target(environment, deleted):
    database, settings, _, _, actor = environment
    scenario = new_id()
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        existing = await rules.create_policy(CreatePolicyCommand(name="已有私有名称", scenario=scenario), actor)
        existing_id = existing.uid
        if deleted:
            await rules.delete_policy(existing_id, DeletePolicyCommand(
                expected_active_version=None, reason="验证软删保留唯一键"), actor)
    async with database.sessions() as session:
        with pytest.raises(InputRejectedError) as rejected:
            await RuleService(session, settings).create_policy(CreatePolicyCommand(name="重复", scenario=scenario), actor)
        assert rejected.value.code == "POLICY_SCENARIO_CONFLICT"
        assert rejected.value.status_code == 409
        assert existing_id not in str(rejected.value) and "已有私有名称" not in str(rejected.value)
        assert not session.new
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=f"scenario-{new_id()}"))
    async with database.sessions() as session:
        independent = await RuleService(session, settings).create_policy(CreatePolicyCommand(name="其他租户", scenario=scenario), other)
        assert independent.uid != existing_id and independent.scenario == scenario
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == actor.tenant_id, AuditRecord.action == "policy.create")) == 1
