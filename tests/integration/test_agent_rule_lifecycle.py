"""实际 DeepAgents 图/工具/checkpoint 的草稿→人工审核→恢复发布→版本执行闭环。"""
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import TypeAdapter
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentMessage, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    ResumeAgentCommand,
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.models import Change, ChangeOrigin, Review, ReviewDecision
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import CompleteRunCommand, EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore

pytestmark = pytest.mark.integration


def lifecycle_bundle(score: int) -> JsonObject:
    """用真实 ZEN 特征节点产生可区分的新旧版本结论。"""
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "score",
                    "kind": "aggregate",
                    "config": {"expressions": {"value": str(score)}},
                },
                {"id": "result", "kind": "output", "bindings": {"score": "nodes.score.value"}},
            ],
            "edges": [],
        }
    }


class RuleLifecycleModel(ScriptedModel):
    """只替换模型网络传输，按真实 ToolMessage 驱动下一步，不伪造任何业务返回。"""

    policy_id: str

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        replies = {
            message.tool_call_id: message
            for message in messages
            if isinstance(message, ToolMessage)
        }
        arguments: JsonObject
        if "lifecycle-create" not in replies:
            action, call_id = "rules_create_draft", "lifecycle-create"
            arguments = {
                "policy_id": self.policy_id,
                "base_version": 1,
                "bundle": lifecycle_bundle(2),
            }
        else:
            content = replies["lifecycle-create"].content
            if not isinstance(content, str):
                raise AssertionError("工具返回应为 JSON 文本")
            created = TypeAdapter(JsonObject).validate_python(json.loads(content))
            change_id = str(created["id"])
            if "lifecycle-check" not in replies:
                action, call_id = "rules_check", "lifecycle-check"
                arguments = {"change_id": change_id, "expected_revision": 1}
            elif "lifecycle-submit" not in replies:
                action, call_id = "rules_submit_review", "lifecycle-submit"
                arguments = {"change_id": change_id, "expected_revision": 1}
            elif "lifecycle-publish" not in replies:
                action, call_id = "rules_publish", "lifecycle-publish"
                arguments = {"change_id": change_id}
            else:
                return ChatResult(
                    generations=[
                        ChatGeneration(
                            message=AIMessage(
                                content="人工审核后已发布新版本",
                                usage_metadata={
                                    "input_tokens": 10,
                                    "output_tokens": 5,
                                    "total_tokens": 15,
                                },
                            )
                        )
                    ]
                )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": action,
                                "args": arguments,
                                "id": call_id,
                            }
                        ],
                        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    )
                )
            ]
        )


@pytest.fixture
async def lifecycle_environment() -> AsyncIterator[tuple]:
    """独立租户，实际 MySQL Saver/Store 与 Runtime 按事件循环生命周期关闭。"""
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    persistence = await AgentPersistenceFactory(
        PersistenceOptions(database_url=settings.database_url)
    ).open()
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id="lifecycle-" + new_id(), username="reviewer", permissions=frozenset(Permission)))
    try:
        yield database, settings, runtime, persistence, actor
    finally:
        await runtime.close()
        await persistence.close()
        await database.close()


async def test_real_agent_drafts_pauses_resumes_publishes_and_changes_new_runs(
    lifecycle_environment,
):
    database, settings, runtime, persistence, actor = lifecycle_environment
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="Agent规则闭环", scenario=new_id()), actor
        )
        baseline = await rules.create(
            policy.uid, CreateChangeCommand(bundle=lifecycle_bundle(1)), actor
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(baseline.uid, revision, actor)
        await rules.submit_review(baseline.uid, revision, actor)
        await rules.approve(baseline.uid, revision, actor)
        await rules.publish(baseline.uid, PublishCommand(idempotency_key=new_id()), actor)
        connection = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="确定性模型传输",
                base_url="https://model.invalid/v1",
                model_ids=["lifecycle"],
                credential=ModelCredential(api_key="integration-only"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=connection["id"], model_id="lifecycle")
        )
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        config.permissions.policy_ids = [policy.uid]
        config.tools.builtin = [
            "rules.create_draft",
            "rules.check",
            "rules.submit_review",
            "rules.publish",
        ]
        profile = await AgentProfileService(session, settings).create(
            CreateAgentCommand(name="规则助手", config=config), actor
        )
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
        policy_id, scenario = policy.uid, policy.scenario
    runs = RunService(database, settings)
    old = await runs.submit(
        EvaluationCommand(
            business_id="validation-business",
            request_id="before-publication",
            scenario=scenario,
            subject_id="customer",
            event_time=datetime.now(UTC),
            data={},
        ),
        actor,
    )
    conversations = ConversationService(database, settings)
    thread = await conversations.create(
        CreateThreadCommand(profile_id=profile["id"], policy_id=policy_id), actor
    )
    accepted = await conversations.send(
        thread["id"],
        SendMessageCommand(
            content="将固定分数改为2，创建草稿、检查并提交审核，然后等待批准发布",
            idempotency_key="lifecycle",
        ),
        actor,
    )
    worker = AgentWorker(
        database,
        settings,
        runtime,
        persistence,
        model_override=RuleLifecycleModel(policy_id=policy_id),
    )
    await worker.execute(accepted["id"])
    paused = await conversations.get_run(accepted["id"], actor)
    assert paused["status"] == RunStatus.WAITING_APPROVAL and paused["writer_stopped"], json.dumps(
        paused, ensure_ascii=False
    )
    async with database.sessions() as session:
        receipts = (
            await session.scalars(
                select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery())
            )
        ).all()
        assert {receipt.tool_call_id for receipt in receipts} == {
            "lifecycle-create",
            "lifecycle-check",
            "lifecycle-submit",
        }
        created = next(
            receipt for receipt in receipts if receipt.tool_call_id == "lifecycle-create"
        )
        change_id = str(created.result["id"])
        change = await session.scalar(select(Change).where(Change.uid == change_id))
        assert change.status == "IN_REVIEW" and change.origin == ChangeOrigin.AGENT_CHAT
        assert change.check_report["passed"]
        rules = RuleService(session, settings)
        assert (await rules.get_policy(policy_id, actor)).active_version == 1
        await rules.approve(change_id, revision, actor)
        review = await session.scalar(
            select(Review).where(
                Review.change_id == select(Change.id).where(Change.uid == change_id).scalar_subquery(), Review.decision == ReviewDecision.APPROVE
            )
        )
        review_id = review.uid
    await conversations.resume(
        accepted["id"], ResumeAgentCommand(decision="approve", review_id=review_id), actor
    )
    await worker.execute(accepted["id"])
    completed = await conversations.get_run(accepted["id"], actor)
    assert completed["status"] == RunStatus.SUCCEEDED and completed["writer_stopped"], json.dumps(
        completed, ensure_ascii=False
    )
    async with database.sessions() as session:
        assert (
            await RuleService(session, settings).get_policy(policy_id, actor)
        ).active_version == 2
        receipts = (
            await session.scalars(
                select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery())
            )
        ).all()
        assert len(receipts) == 4
        published = next(
            receipt for receipt in receipts if receipt.tool_call_id == "lifecycle-publish"
        )
        assert published.result["version"] == 2
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.tool_calls == 4
        messages = (
            await session.scalars(
                select(AgentMessage).where(
                    AgentMessage.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery(), AgentMessage.role == "assistant"
                )
            )
        ).all()
        assert len(messages) == 1 and "已发布" in messages[0].content
    fresh = await runs.submit(
        EvaluationCommand(
            business_id="validation-business",
            request_id="after-publication",
            scenario=scenario,
            subject_id="customer",
            event_time=datetime.now(UTC),
            data={},
        ),
        actor,
    )
    for run, expected in [(old, 1), (fresh, 2)]:
        claim = await runs.claim(run.uid)
        assert claim is not None
        outcome = await runtime.policy_runner.evaluate(
            PolicyCompiler().compile(PolicyBundle.model_validate(claim.bundle)),
            claim.inputs,
            claim.context,
            DbSnapshotStore(database, claim),
        )
        await runs.complete(
            claim,
            CompleteRunCommand(
                result=outcome.result, trace=outcome.trace, bundle_digest=outcome.bundle_digest
            ),
        )
        finished = await runs.get(run.uid, actor)
        assert finished.policy_version == expected and finished.result == {"score": expected}
    # 重复派发已完成 Agent 不应重新发起发布或添加消息。
    await worker.execute(accepted["id"])
    async with database.sessions() as session:
        assert (
            await RuleService(session, settings).get_policy(policy_id, actor)
        ).active_version == 2
