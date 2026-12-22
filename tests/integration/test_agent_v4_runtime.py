"""v4 的真实图、Saver/Store、固定 Skill 和只读工作区；模型推理仅为本地脚本。"""
import os
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.factory import AgentFactory
from agent_platform.adapters.agent_runtime.memory import AgentMemoryCleaner, CleanupMemoryCommand
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.purge import AgentThreadPurgeService, PurgeThreadCommand
from agent_platform.modules.agents.purge_worker import AgentThreadPurgeWorker, PurgeWorkerOptions
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    CreateAgentCommand,
    CreateSkillCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    ResumeAgentCommand,
    SendMessageCommand,
    SkillBinding,
    UpdateAgentCommand,
    UpdateSkillCommand,
)
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture(autouse=True)
def local_target_before_fixtures():
    """本模块的全部合成写入限定为已授权的本机隔离数据库。"""
    url = make_url(Settings().database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


class SkillDirectoryModel(ScriptedModel):
    """观察真实 SDK 传来的 system 目录后按固定路径读技能；不伪造目录发现。"""

    expected_names: list[str] = []
    skill_path: str = ""
    attempted_write: bool = False
    systems: list[str] = []

    def _reply(self, messages):
        system = "\n".join(
            str(item.content) for item in messages if isinstance(item, SystemMessage)
        )
        self.systems.append(system)
        positions = [system.index(f"/skills/{name}") for name in self.expected_names]
        assert positions == sorted(positions), system
        last_user = max(
            index for index, item in enumerate(messages) if isinstance(item, HumanMessage)
        )
        receipts = [item for item in messages[last_user:] if isinstance(item, ToolMessage)]
        if not receipts and (self.skill_path or self.attempted_write):
            name = "write_file" if self.attempted_write else "read_file"
            arguments = (
                {"file_path": "/workspace/forbidden.md", "content": "不允许的写入"}
                if self.attempted_write
                else {"file_path": self.skill_path}
            )
            result = AIMessage(
                content="", tool_calls=[{"name": name, "args": arguments, "id": "v4-file"}]
            )
        else:
            if self.skill_path:
                assert "固定正文" in str(receipts[-1].content) and "更新正文" not in str(
                    receipts[-1].content
                )
            result = AIMessage(content="完成")
        # 本地模型明确报告确定性用量，避免缺失usage保留大额度预留而遮蔽Skill断言。
        result.usage_metadata = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        return ChatResult(generations=[ChatGeneration(message=result)])


async def prepare(
    environment,
    *,
    skills=True,
    readonly=False,
    interrupted=False,
    memory=True,
    cross_thread=False,
    json_input=False,
    frontmatter=False,
):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        model = await assets.create_model(
            ModelConnectionCommand(
                    capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=True, top_p=True),
                name="v4本地推理替身",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="unused"),
            ),
            actor,
        )
        selected = []
        if skills:
            for title in ("第一", "第二"):
                content = f"固定正文{title}"
                if frontmatter:
                    name = "first-method" if title == "第一" else "second-method"
                    content = f"---\nname: {name}\ndescription: 固定工作方法\n---\n{content}"
                selected.append(
                    await assets.create_skill(
                        CreateSkillCommand(name=title, content=content), actor
                    )
                )
            selected.sort(key=lambda item: item["id"], reverse=True)
        config = CreateAgentCommand(name="v4").config
        config.model.connection_id = model["id"]
        config.model.model_id = "fake"
        config.skills = [SkillBinding(skill_id=item["id"], revision=1) for item in selected]
        config.memory.enabled = memory
        config.memory.cross_thread = cross_thread
        if json_input:
            config.prompt.input_mode = "json"
            config.prompt.input_schema = {"type": "object"}
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        if readonly:
            config.workspace.mode = "read_only"
        if interrupted:
            config.tools.builtin = ["rules.list"]
            config.execution.interrupt_tools = ["rules.list"]
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(CreateAgentCommand(name="v4运行验收", config=config), actor)
        await profiles.publish(profile["id"], 1, actor)
        if selected:
            await assets.update_skill(
                selected[0]["id"],
                UpdateSkillCommand(expected_revision=1, content="更新正文，不应进入固定运行"),
                actor,
            )
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    return conversations, thread, profile, config, selected


@pytest.mark.parametrize("frontmatter", [False, True])
@pytest.mark.parametrize("atomic_debug", [False, True])
async def test_real_sdk_skill_order_fixed_body_and_new_turn_rebuild(
    environment, monkeypatch, frontmatter, atomic_debug
):
    database, settings, runtime, persistence, actor = environment
    graphs = []
    original = AgentFactory.create

    def capture(factory, build):
        graph = original(factory, build)
        graphs.append(graph)
        return graph

    monkeypatch.setattr(AgentFactory, "create", capture)
    conversations, thread, profile, config, skills = await prepare(
        environment, frontmatter=frontmatter
    )
    plan = SkillPresentationPlan.create(skills)
    model = SkillDirectoryModel(
        expected_names=[item["id"] for item in skills],
        skill_path=plan.skills[0].path,
    )
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="第一轮", idempotency_key="first"), actor
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        accepted["id"]
    )
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"
    assert model.systems and "Skills" in model.systems[0]
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        checkpoint_id = extension.checkpoint_id
    state = await graphs[0].aget_state({"configurable": {"thread_id": checkpoint_id}})
    assert [item["name"] for item in state.values["skills_metadata"]] == [
        item.runtime_name for item in plan.skills
    ]
    config.skills = config.skills[1:]
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        await profiles.update(
            profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        await profiles.publish(profile["id"], 2, actor)
    if not atomic_debug:
        await conversations.adopt_profile_revision(
            thread["id"],
            AdoptProfileRevisionCommand(
                expected_profile_revision=1, revision=2, reason="明确采用解绑后的技能配置"
            ),
            actor,
        )
    model = SkillDirectoryModel(
        expected_names=[skills[1]["id"]],
        skill_path=plan.skills[1].path,
    )
    second = await conversations.send(
        thread["id"], SendMessageCommand(content="第二轮", idempotency_key="second",
            debug_revision=2 if atomic_debug else None,
            expected_profile_revision=1 if atomic_debug else None), actor
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        second["id"]
    )
    assert (await conversations.get_run(second["id"], actor))["status"] == "SUCCEEDED"
    state = await graphs[-1].aget_state({"configurable": {"thread_id": checkpoint_id}})
    assert [item["name"] for item in state.values["skills_metadata"]] == [
        plan.skills[1].runtime_name
    ]
    assert all(skills[0]["id"] not in path for path in state.values["files"])
    assert [item.content for item in state.values["messages"] if isinstance(item, HumanMessage)] == ["第一轮", "第二轮"]


async def test_readonly_directory_and_forged_write_are_denied(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, _, _, _ = await prepare(environment, skills=False, readonly=True)
    model = SkillDirectoryModel(attempted_write=True)
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="禁止写入", idempotency_key="first"), actor
    )
    await AgentWorker(database, settings, runtime, persistence, model_override=model).execute(
        accepted["id"]
    )
    result = await conversations.get_run(accepted["id"], actor)
    assert "write_file" not in model.shown_tools and "edit_file" not in model.shown_tools
    assert result["status"] == "FAILED" and result["error"]["code"] == "AGENT_TOOL_DENIED", result
    assert result["writer_stopped"]


@pytest.mark.parametrize("memory", [False, True])
async def test_extra_builtin_interrupt_uses_existing_approval_binding(
    environment, memory, monkeypatch
):
    database, settings, runtime, persistence, actor = environment
    graphs = []
    original = AgentFactory.create

    def capture(factory, build):
        graph = original(factory, build)
        graphs.append(graph)
        return graph

    monkeypatch.setattr(AgentFactory, "create", capture)
    conversations, thread, _, _, _ = await prepare(
        environment, interrupted=True, memory=memory, frontmatter=True
    )
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="受控读取", idempotency_key="first"), actor
    )
    worker = AgentWorker(
        database, settings, runtime, persistence, model_override=ScriptedModel(action="rules_list")
    )
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.tool_calls == 0
        checkpoint_id = extension.checkpoint_id
    sdk_config = {"configurable": {"thread_id": checkpoint_id}}
    paused = await graphs[0].aget_state(sdk_config)
    assert len(paused.values["skills_metadata"]) == 2
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    resumed = await graphs[-1].aget_state(sdk_config)
    assert resumed.values["skills_metadata"] == paused.values["skills_metadata"]
    assert resumed.values["files"] == paused.values["files"]


@pytest.mark.parametrize("memory", [False, True])
async def test_v4_context_reuse_follows_thread_or_run_scope(environment, memory):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, _, _, _ = await prepare(environment, skills=False, memory=memory)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel())
    first = await conversations.send(
        thread["id"], SendMessageCommand(content="必须区分的首轮", idempotency_key="first"), actor
    )
    await worker.execute(first["id"])
    second = await conversations.send(
        thread["id"], SendMessageCommand(content="第二轮", idempotency_key="second"), actor
    )
    await worker.execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    assert ("必须区分的首轮" in result["result"]["content"]) == memory
    async with database.sessions() as session:
        first_extension = await extension_by_uid(session, first["id"])
        second_extension = await extension_by_uid(session, second["id"])
        assert (first_extension.checkpoint_id == second_extension.checkpoint_id) == memory


async def test_v4_json_experience_real_store_and_precise_coordinated_purge(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, profile, _, _ = await prepare(
        environment, skills=False, cross_thread=True, json_input=True
    )
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel())
    first = await conversations.send(
        thread["id"],
        SendMessageCommand(
            content="合成业务输入",
            structured_input={"amount": 123, "marker": "固定JSON来源"},
            idempotency_key="first",
        ),
        actor,
    )
    await worker.execute(first["id"])
    assert (await conversations.get_run(first["id"], actor))["status"] == "SUCCEEDED"
    namespace = ("agent_memory", actor.tenant_id, profile["id"], actor.id, "v4")
    item = await persistence.store.aget(namespace, first["id"])
    assert item and '"amount":123' in item.value["input"] and item.value["run_id"] == first["id"]
    assert await persistence.store.aget(namespace[:-1], first["id"]) is None
    other = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    second = await conversations.send(
        other["id"],
        SendMessageCommand(structured_input={"current": True}, idempotency_key="second"),
        actor,
    )
    await worker.execute(second["id"])
    result = await conversations.get_run(second["id"], actor)
    assert result["status"] == "SUCCEEDED" and "固定JSON来源" in result["result"]["content"], result
    service = AgentThreadPurgeService(database)
    await service.request(
        thread["id"], PurgeThreadCommand(confirmed=True, reason="清理本测试会话并验证v4范围"), actor
    )
    purger = AgentThreadPurgeWorker(
        database,
        persistence,
        PurgeWorkerOptions(discovery_batch_size=1, sdk_batch_size=1, projection_batch_size=1),
    )
    for _ in range(100):
        if (await service.status(thread["id"], actor))["state"] == "PURGED":
            break
        assert await purger.process(thread["id"])
    assert (await service.status(thread["id"], actor))["state"] == "PURGED"
    assert await persistence.store.aget(namespace, first["id"]) is None
    assert await persistence.store.aget(namespace, second["id"]) is not None
    async with database.sessions() as session:
        retained = await session.scalar(select(Run).where(Run.uid == first["id"]))
        assert (
            retained.status == "SUCCEEDED" and retained.inputs["structured_input"]["amount"] == 123
        )


async def test_real_store_ttl_handles_legacy_and_v4_without_cross_identity_cleanup(environment):
    """复用控制进程的清理器，仅扫描本测试精确身份范围，绝不运行全局 sweep。"""
    _, _, _, persistence, actor = environment
    base = ("agent_memory", actor.tenant_id, "ttl-profile", actor.id)
    other = ("agent_memory", actor.tenant_id, "ttl-profile", "other-identity")
    now = datetime.now(UTC)
    expired = {"expires_at": (now - timedelta(seconds=1)).isoformat()}
    fresh = {"expires_at": (now + timedelta(days=1)).isoformat()}
    records = [
        (base, "old-expired", expired),
        ((*base, "v4"), "new-expired", expired),
        (base, "old-fresh", fresh),
        ((*base, "v4"), "new-fresh", fresh),
        (other, "untouched", expired),
    ]
    try:
        for namespace, key, value in records:
            await persistence.store.aput(namespace, key, value)
        cleaner = AgentMemoryCleaner(persistence.store, scope=base[1:])
        result = await cleaner.sweep(CleanupMemoryCommand(limit=10))
        assert result.scanned == 4 and result.deleted == 2
        for namespace, key, value in records:
            remaining = await persistence.store.aget(namespace, key)
            assert (remaining is not None) == (value is fresh or namespace == other)
    finally:
        for namespace, key, _ in records:
            await persistence.store.adelete(namespace, key)
