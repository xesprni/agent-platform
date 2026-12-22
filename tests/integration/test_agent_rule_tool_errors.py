"""真实RuleToolGateway/ORM/SDK错误反馈；仅模型传输为确定性替身。"""

import json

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
from agent_platform.modules.agents.models import AgentEvent, AgentRun, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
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
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.schemas import CreateChangeCommand, CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration


class RuleReadCorrectionModel(ScriptedModel):
    """从真实候选目录取ID，先重现缺省/错误参数，再消费错误消息修正。"""

    wrong_policy_id: str | None = None
    observed_error: dict = {}
    corrected_result: dict = {}
    requests_seen: int = 0

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        self.requests_seen += 1
        received = {item.tool_call_id: item for item in messages if isinstance(item, ToolMessage)}
        if "directory" not in received:
            name, identifier, arguments = "rules_list_drafts", "directory", {}
        else:
            directory = json.loads(str(received["directory"].content))
            candidate = directory["items"][0]
            if "bad-read" not in received:
                name, identifier = "rules_get", "bad-read"
                arguments = {"change_id": candidate["id"]}
                if self.wrong_policy_id is not None:
                    arguments["policy_id"] = self.wrong_policy_id
            elif "corrected-read" not in received:
                error = received["bad-read"]
                assert error.status == "error"
                self.observed_error = json.loads(str(error.content))["error"]
                name, identifier = "rules_get", "corrected-read"
                arguments = {"policy_id": candidate["policy_id"], "change_id": candidate["id"]}
            else:
                self.corrected_result = json.loads(str(received["corrected-read"].content))
                assert self.corrected_result["change"]["id"] == candidate["id"]
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已按目录修正参数并读取候选"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content="", tool_calls=[{"name": name, "id": identifier, "args": arguments}]))])


async def setup_read(environment, *, selected_scope=False):
    """真实创建未绑定策略的会话；目录与工具只在当前测试租户内运行。"""
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="读取纠错策略", scenario=new_id()), actor)
        candidate = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            name="读取纠错模型替身", base_url="https://model.invalid/v1", model_ids=["fake"],
            credential=ModelCredential(api_key="synthetic"),
            capabilities=ModelCapabilities(streaming=True, structured_output=False, temperature=False, top_p=False)), actor)
        config = AgentConfig(
            model=RequestModelSelection(connection_id=model["id"], model_id="fake"),
            tools=ScopedToolOptions(builtin=["rules.list_drafts", "rules.get"]),
            permissions=ResourcePermissions(policy_scope="selected" if selected_scope else "tenant", policy_ids=[policy.uid]))
        config.execution.max_tokens = 200000
        config.memory.context_token_budget = 128000
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="规则读取纠错", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="读取候选", idempotency_key=new_id()), actor)
    return conversations, accepted, policy.uid, candidate.uid


@pytest.mark.parametrize("missing_policy", [True, False])
async def test_real_rule_lookup_error_is_feedback_and_model_continues(environment, missing_policy):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, policy_id, change_id = await setup_read(environment)
    model = RuleReadCorrectionModel(wrong_policy_id=None if missing_policy else new_id())
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "SUCCEEDED", run
    expected_code = "INVALID_TOOL_ARGUMENTS" if missing_policy else "POLICY_NOT_FOUND"
    assert model.observed_error["code"] == expected_code
    assert model.observed_error["recoverable"] is True and model.requests_seen == 4
    assert "policy_id" in model.observed_error["message"]
    assert model.corrected_result["id"] == policy_id
    assert model.corrected_result["change"]["id"] == change_id
    assert run["result"]["content"] == "已按目录修正参数并读取候选"
    async with database.sessions() as session:
        run_id = select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()
        extension = await session.scalar(select(AgentRun).where(AgentRun.run_id == run_id))
        assert extension.model_calls == 4 and extension.tool_calls == 3
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == run_id))).all()
        assert {item.tool_call_id for item in receipts} == {"directory", "corrected-read"}
        completed = (await session.scalars(select(AgentEvent.payload).where(
            AgentEvent.run_id == run_id, AgentEvent.type == "tool.completed"))).all()
        assert next(item for item in completed if item["tool_call_id"] == "bad-read")["status"] == "error"
        assert next(item for item in completed if item["tool_call_id"] == "corrected-read")["status"] == "success"
        assert (await RuleService(session, settings).get(change_id, actor)).revision == 1


async def test_rule_lookup_scope_denial_still_stops_before_model_correction(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, accepted, _, _ = await setup_read(environment, selected_scope=True)
    model = RuleReadCorrectionModel(wrong_policy_id=new_id())
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(accepted["id"])
    run = await conversations.get_run(accepted["id"], actor)
    assert run["status"] == "FAILED"
    assert run["error"]["code"] == "POLICY_SCOPE_FORBIDDEN"
    assert model.requests_seen == 2 and not model.observed_error and not model.corrected_result
