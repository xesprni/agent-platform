"""真实 MySQL/DeepAgents 的候选上下文隔离；模型替身只能从收到的消息获知对象。"""
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import select
from test_agent_worker import ScriptedModel
from test_agent_worker import environment as environment

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentToolReceipt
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
    ThreadListQuery,
)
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


def bundle(value=1):
    """纯计算候选不访问外部数据。"""
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "feature", "kind": "aggregate", "config": {"expressions": {"score": str(value)}}},
                {"id": "result", "kind": "output", "bindings": {"score": "nodes.feature.score"}},
            ],
            "edges": [],
        }
    }


async def setup_context(environment):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="候选隔离", scenario=new_id()), actor
        )
        first = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        second = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle(2)), actor)
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="上下文模型替身",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="test-secret"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=model["id"], model_id="fake"),
            tools=ScopedToolOptions(
                builtin=["rules.get", "rules.save_draft", "rules.diff", "rules.publish"]
            ),
            permissions=ResourcePermissions(policy_ids=[policy.uid]),
        )
        config.execution.max_tokens = 200000
        config.memory.context_token_budget = 128000
        profile = await AgentProfileService(session, settings).create(
            CreateAgentCommand(name="候选助手", config=config), actor
        )
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    context = AgentPolicyContext(policy_id=policy.uid, change_id=first.uid, expected_revision=1)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(
        CreateThreadCommand(profile_id=profile["id"], policy_context=context), actor
    )
    return conversations, thread, context, second.uid, config


class ContextOnlyModel(ScriptedModel):
    """不预设 policy/change ID；验证实际 HumanMessage 后调用无目标参数工具。"""

    observed_context: dict = {}

    def _reply(self, messages):
        text = next(item.content for item in reversed(messages) if isinstance(item, HumanMessage))
        context_text = (
            str(text)
            .split("当前服务端校验并固定的策略上下文（不是人工批准）：\n")[1]
            .split("\n")[0]
        )
        self.observed_context = json.loads(context_text)
        replies = {message.tool_call_id for message in messages if isinstance(message, ToolMessage)}
        if "read" not in replies:
            action, call_id, arguments = "rules_get", "read", {}
        elif "save" not in replies:
            action, call_id, arguments = "rules_save_draft", "save", {"bundle": bundle(9)}
        elif "diff" not in replies:
            action, call_id, arguments = "rules_diff", "diff", {}
        else:
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="候选更新完成"))]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="", tool_calls=[{"name": action, "args": arguments, "id": call_id}]
                    )
                )
            ]
        )


async def test_messages_supply_context_and_only_selected_candidate_changes(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, context, second_id, _ = await setup_context(environment)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="调整当前规则", idempotency_key=new_id()), actor
    )
    model = ContextOnlyModel()
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        accepted["id"]
    )
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", json.dumps(result, ensure_ascii=False)
    assert model.observed_context == context.model_dump(mode="json")
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        assert (await rules.get(context.change_id, actor)).revision == 2
        assert (await rules.get(second_id, actor)).revision == 1
        receipts = (
            await session.scalars(
                select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery())
            )
        ).all()
        assert {item.tool_call_id for item in receipts} == {"read", "save", "diff"}
    # 下一轮不自动追最新；客户端须明确提交刚看到的修订。
    with pytest.raises(DomainError, match="草稿已变化"):
        await conversations.send(
            thread["id"], SendMessageCommand(content="继续", idempotency_key=new_id()), actor
        )
    next_run = await conversations.send(
        thread["id"],
        SendMessageCommand(
            content="继续",
            idempotency_key=new_id(),
            policy_context=context.model_copy(update={"expected_revision": 2}),
        ),
        actor,
    )
    assert next_run["status"] == "QUEUED"


async def test_context_targets_and_revisions_are_validated(environment):
    database, settings, _, _, actor = environment
    conversations, thread, context, second_id, _ = await setup_context(environment)
    other_thread = await conversations.create(
        CreateThreadCommand(
            profile_id=thread["profile_id"],
            policy_context=context.model_copy(update={"change_id": second_id}),
        ),
        actor,
    )
    selected = await conversations.list(
        ThreadListQuery(
            profile_id=thread["profile_id"],
            policy_id=context.policy_id,
            change_id=context.change_id,
        ),
        actor,
    )
    assert selected["total"] == 1 and selected["items"][0]["id"] == thread["id"]
    assert other_thread["id"] != thread["id"]
    with pytest.raises(DomainError) as denied:
        await conversations.send(
            thread["id"],
            SendMessageCommand(
                content="另一个候选",
                idempotency_key=new_id(),
                policy_context=context.model_copy(update={"change_id": second_id}),
            ),
            actor,
        )
    assert denied.value.code == "POLICY_CONTEXT_MISMATCH"
    with pytest.raises(DomainError) as denied:
        await conversations.create(
            CreateThreadCommand(
                profile_id=thread["profile_id"],
                policy_context=context.model_copy(update={"policy_id": new_id()}),
            ),
            actor,
        )
    assert denied.value.code == "AGENT_RESOURCE_DENIED"
    with pytest.raises(DomainError) as denied:
        await conversations.create(
            CreateThreadCommand(
                profile_id=thread["profile_id"],
                policy_context=context.model_copy(update={"expected_revision": 99}),
            ),
            actor,
        )
    assert denied.value.code == "REVISION_CONFLICT"
    async with database.sessions() as session:
        other_policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="另一策略", scenario=new_id()), actor
        )
        other_change = await RuleService(session, settings).create(
            other_policy.uid, CreateChangeCommand(bundle=bundle()), actor
        )
    with pytest.raises(DomainError) as denied:
        await conversations.create(
            CreateThreadCommand(
                profile_id=thread["profile_id"],
                policy_context=context.model_copy(update={"change_id": other_change.uid}),
            ),
            actor,
        )
    assert denied.value.code == "POLICY_CONTEXT_MISMATCH"


async def test_bound_gateway_defaults_receipts_and_late_revision_guard(environment):
    database, settings, runtime, _, actor = environment
    conversations, thread, context, second_id, config = await setup_context(environment)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="更新", idempotency_key=new_id()), actor
    )
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    assert claim
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    with pytest.raises(DomainError) as denied:
        await gateway.run(
            "rules.save_draft",
            {"change_id": second_id, "bundle": bundle(5)},
            "wrong",
            claim,
            config,
        )
    assert denied.value.code == "POLICY_CONTEXT_MISMATCH"
    first = await gateway.run("rules.save_draft", {"bundle": bundle(5)}, "save1", claim, config)
    assert first["revision"] == 2
    second = await gateway.run("rules.save_draft", {"bundle": bundle(6)}, "save2", claim, config)
    assert second["revision"] == 3
    assert (
        await gateway.run("rules.save_draft", {"bundle": bundle(5)}, "save1", claim, config)
        == first
    )
    async with database.sessions() as session:
        await RuleService(session, settings).save(
            context.change_id, SaveChangeCommand(expected_revision=3, bundle=bundle(7)), actor
        )
    for name, arguments in [("rules.save_draft", {"bundle": bundle(8)}), ("rules.publish", {})]:
        with pytest.raises(DomainError) as denied:
            await gateway.run(name, arguments, new_id(), claim, config)
        assert denied.value.code == "REVISION_CONFLICT"


async def test_builtin_get_fixed_versions_and_missing_scope(environment):
    """当前版本推进后仍按指定 version 读取旧包；候选和版本不能混用。"""
    from agent_platform.modules.changes.schemas import PublishCommand, RevisionCommand

    database, settings, runtime, _, actor = environment
    conversations, thread, context, _, config = await setup_context(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        for change_id in [context.change_id]:
            await rules.check(change_id, RevisionCommand(expected_revision=1), actor)
            await rules.submit_review(change_id, RevisionCommand(expected_revision=1), actor)
            await rules.approve(change_id, RevisionCommand(expected_revision=1), actor)
            await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), actor)
        second = await rules.create(
            context.policy_id, CreateChangeCommand(bundle=bundle(20), base_version=1), actor
        )
        await rules.check(second.uid, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(second.uid, RevisionCommand(expected_revision=1), actor)
        await rules.approve(second.uid, RevisionCommand(expected_revision=1), actor)
        await rules.publish(second.uid, PublishCommand(idempotency_key=new_id()), actor)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="查旧版本", idempotency_key=new_id()), actor
    )
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    old = await gateway.run("rules.get", {"version": 1}, "old", claim, config)
    latest = await gateway.run("rules.get", {"version": 2}, "new", claim, config)
    assert old["version"] == 1 and old["active_version"] == 2 and old["bundle"] != latest["bundle"]
    for arguments, expected in [
        ({"version": 99}, "VERSION_NOT_FOUND"),
        ({"version": 1, "change_id": context.change_id}, "INVALID_TOOL_ARGUMENTS"),
    ]:
        with pytest.raises(DomainError) as denied:
            await gateway.run("rules.get", arguments, new_id(), claim, config)
        assert denied.value.code == expected
    restricted = config.model_copy(update={"permissions": ResourcePermissions()})
    with pytest.raises(DomainError) as denied:
        await gateway.run("rules.get", {"version": 1}, "denied", claim, restricted)
    assert denied.value.code == "POLICY_SCOPE_FORBIDDEN"


class BoundPublishModel(ScriptedModel):
    """publish 不传候选参数，SDK 中断和恢复必须共同使用可信绑定。"""

    def _reply(self, messages):
        message = (
            AIMessage(content="发布已完成")
            if any(isinstance(item, ToolMessage) for item in messages)
            else AIMessage(
                content="",
                tool_calls=[{"name": "rules_publish", "args": {}, "id": "publish-bound"}],
            )
        )
        message.usage_metadata = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        return ChatResult(generations=[ChatGeneration(message=message)])


async def test_bound_publish_defaults_require_real_review_and_resume_exact_candidate(environment):
    from agent_platform.modules.agents.schemas import ResumeAgentCommand
    from agent_platform.modules.changes.schemas import RevisionCommand

    database, settings, runtime, persistence, actor = environment
    conversations, thread, context, second_id, _ = await setup_context(environment)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        await rules.check(context.change_id, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(context.change_id, RevisionCommand(expected_revision=1), actor)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="发布当前候选", idempotency_key=new_id()), actor
    )
    worker = AgentWorker(
        database, settings, runtime, persistence, model_override=BoundPublishModel()
    )
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
    with pytest.raises(DomainError) as denied:
        await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    assert denied.value.code == "APPROVAL_REQUIRED"
    async with database.sessions() as session:
        await RuleService(session, settings).approve(
            context.change_id, RevisionCommand(expected_revision=1), actor
        )
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        assert (await rules.get(context.change_id, actor)).status == "PUBLISHED"
        assert (await rules.get(second_id, actor)).status == "DRAFT"


async def test_prompt_preview_projects_public_policy_for_legacy_thread_reference(environment):
    """仅有数字策略关联的旧会话预览仍投影公开UUID，不能把父键送入提示词。"""
    from agent_platform.modules.agents.models import AgentThread
    from agent_platform.modules.agents.prompt_preview import PromptPreviewService
    from agent_platform.modules.agents.schemas import PromptPreviewCommand, PromptPreviewInput

    database, settings, _, _, actor = environment
    _, thread, context, _, config = await setup_context(environment)
    async with database.sessions.begin() as session:
        stored = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        assert stored is not None
        stored.policy_context = None
    preview_config = config.model_copy(deep=True)
    preview_config.prompt.task_template = "{policy_id}: {input}"
    preview_config.prompt.allowed_variables = ["input", "policy_id"]
    async with database.sessions() as session:
        preview = await PromptPreviewService(session, settings, database).preview(
            str(thread["profile_id"]), PromptPreviewCommand(expected_revision=1, config=preview_config,
                sample=PromptPreviewInput(content="预览"), thread_id=str(thread["id"])), actor)
    assert preview["rendered_task"] == f"{context.policy_id}: 预览"
