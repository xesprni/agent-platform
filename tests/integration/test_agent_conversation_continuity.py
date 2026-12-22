"""真实 MySQL/Saver 验证自动创建防重和跨修订连续调试；仅模型网络使用替身。"""
import asyncio

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import SystemMessage
from runtime_fixtures import extension_by_uid
from sqlalchemy import func, select
from test_agent_fixed_configuration import new_revision
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import (
    AgentMessage,
    AgentThread,
    AgentToolReceipt,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.purge import PurgeState
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateThreadCommand,
    SendMessageCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


class InspectingModel(ScriptedModel):
    """额外保留实际模型输入，用于证明新提示词与旧消息同时进入第二轮。"""

    system_text: str = ""

    def _reply(self, messages):
        self.system_text = "\n".join(str(item.content) for item in messages if isinstance(item, SystemMessage))
        return super()._reply(messages)


async def test_creation_idempotency_concurrency_default_revision_and_scope(environment):
    database, settings, _, _, actor = environment
    conversations, initial, _ = await start(environment)
    command = CreateThreadCommand(profile_id=initial["profile_id"], title="自动创建", idempotency_key=new_id())
    first, duplicate = await asyncio.gather(conversations.create(command, actor), conversations.create(command, actor))
    assert first["id"] == duplicate["id"]
    await new_revision(database, settings, actor, initial["profile_id"])
    again = await conversations.create(command, actor)
    assert again["id"] == first["id"] and again["profile_revision"] == 1
    with pytest.raises(DomainError) as conflict:
        await conversations.create(command.model_copy(update={"title": "另一请求"}), actor)
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    other = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=actor.tenant_id,
        username=f"other-{new_id()}", permissions=frozenset(item.value for item in Permission)))
    independent = await conversations.create(command, other)
    assert independent["id"] != first["id"]
    async with database.sessions() as session:
        count = await session.scalar(select(func.count()).select_from(AgentThread).where(
            AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id,
            AgentThread.creation_key_digest == digest(command.idempotency_key)))
        assert count == 1


async def test_creation_replay_never_recreates_purged_thread(environment):
    database, _, _, _, actor = environment
    conversations, initial, _ = await start(environment)
    command = CreateThreadCommand(profile_id=initial["profile_id"], idempotency_key=new_id())
    first = await conversations.create(command, actor)
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == first["id"]))
        row.purge_state = PurgeState.PURGED
    with pytest.raises(DomainError) as purged:
        await conversations.create(command, actor)
    assert purged.value.code == "THREAD_PURGED"
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentThread).where(
            AgentThread.tenant_id == actor.tenant_id, AgentThread.creation_key_digest == digest(command.idempotency_key))) == 1


async def test_debug_adoption_keeps_checkpoint_and_changes_next_configuration(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, first = await start(environment, tools=["rules.list"], content="请记住第一轮事实")
    first_model = InspectingModel(action="rules_list")
    await AgentWorker(database, settings, runtime, persistence, model_override=first_model).execute(first["id"])
    assert (await conversations.get_run(first["id"], actor))["status"] == "SUCCEEDED"
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        config = AgentConfig.model_validate((await profiles.revision(profile, 1)).config)
        config.prompt.system_prompt = "第二版专用提示词：保留已有证据继续分析。"
        config.tools.builtin = []
        revised = await profiles.update(thread["profile_id"], UpdateAgentCommand(expected_revision=1, config=config), actor)
    command = SendMessageCommand(content="继续第二轮", idempotency_key=new_id(), debug_revision=revised["revision"],
                                 expected_profile_revision=1)
    second = await conversations.send(thread["id"], command, actor)
    assert second["profile_revision"] == 2
    assert (await conversations.send(thread["id"], command, actor))["id"] == second["id"]
    second_model = InspectingModel()
    await AgentWorker(database, settings, runtime, persistence, model_override=second_model).execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert "请记住第一轮事实" in result["result"]["content"]
    assert "继续第二轮" in result["result"]["content"]
    assert "第二版专用提示词" in second_model.system_text
    assert "rules_list" not in second_model.shown_tools
    async with database.sessions() as session:
        original = await session.scalar(select(Run).where(Run.uid == first["id"]))
        first_extension = await extension_by_uid(session, first["id"])
        second_extension = await extension_by_uid(session, second["id"])
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        assert original.bundle["profile_revision"] == 1
        assert row.profile_revision == 2 and row.checkpoint_generation == 0
        assert first_extension.checkpoint_id == second_extension.checkpoint_id
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id.in_([first_extension.run_id, second_extension.run_id]))) == 1
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.resource_id == thread["id"],
            AuditRecord.action == "agent.thread.profile.adopt"))).all()
        assert len(audits) == 1 and audits[0].payload["run_id"] == second["id"]


async def test_debug_adoption_busy_stale_permission_and_validation_rollback(environment):
    database, settings, _, _, actor = environment
    conversations, thread, first = await start(environment)
    revision = await new_revision(database, settings, actor, thread["profile_id"], publish=False)
    command = SendMessageCommand(content="下一轮", idempotency_key=new_id(), debug_revision=revision, expected_profile_revision=1)
    with pytest.raises(DomainError) as busy:
        await conversations.send(thread["id"], command, actor)
    assert busy.value.code == "THREAD_BUSY"
    await conversations.cancel(first["id"], actor)
    with pytest.raises(DomainError) as stale:
        await conversations.send(thread["id"], command.model_copy(update={"expected_profile_revision": 3}), actor)
    assert stale.value.code == "THREAD_PROFILE_CONFLICT"
    restricted = actor.model_copy(update={"permissions": frozenset({Permission.READ.value, Permission.EXECUTE.value})})
    with pytest.raises(DomainError):
        await conversations.send(thread["id"], command, restricted)
    with pytest.raises(DomainError):
        await conversations.send(thread["id"], command.model_copy(update={"structured_input": {"unexpected": True}}), actor)
    async with database.sessions() as session:
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        assert row.profile_revision == 1 and row.active_run_id is None
        assert await session.scalar(select(func.count()).select_from(AgentMessage).where(AgentMessage.thread_id == row.id)) == 1
    accepted = await conversations.send(thread["id"], command, actor)
    assert accepted["profile_revision"] == revision
    await conversations.cancel(accepted["id"], actor)
    with pytest.raises(DomainError) as unpublished:
        await conversations.send(thread["id"], SendMessageCommand(content="普通对话", idempotency_key=new_id()), actor)
    assert unpublished.value.code == "AGENT_NOT_PUBLISHED"


async def test_legacy_stored_digest_remains_retryable(environment):
    database, _, _, _, actor = environment
    conversations, thread, first = await start(environment)
    old_shape = {"content": "第一轮", "structured_input": None, "idempotency_key": "first",
                 "debug_revision": None, "policy_context": None}
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, first["id"])
        extension.input_digest = digest(old_shape)
    retried = await conversations.send(thread["id"], SendMessageCommand.model_validate(old_shape), actor)
    assert retried["id"] == first["id"]
