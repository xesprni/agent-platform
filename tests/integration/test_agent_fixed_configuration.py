"""真实 MySQL 验证固定 Profile 依赖、会话显式采用、旧事实兼容和 live 撤权。"""
import pytest
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
from agent_platform.adapters.agent_runtime.mcp import MCPRemoteClient
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision, AgentThread
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    AgentConfig,
    CreateThreadCommand,
    MCPBinding,
    MCPConnectionCommand,
    ModelCredential,
    SendMessageCommand,
    UpdateAgentCommand,
    UpdateMCPConnectionCommand,
    UpdateModelConnectionCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def new_revision(database, settings, actor, profile_id, *, publish=True):
    """另存配置模拟用户显式发布；不修改已有不可变行。"""
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        profile = await service.get(profile_id, actor)
        config = AgentConfig.model_validate(
            (await service.revision(profile, profile.revision)).config
        )
        changed = await service.update(
            profile_id, UpdateAgentCommand(expected_revision=profile.revision, config=config), actor
        )
        if publish:
            await service.publish(profile_id, changed["revision"], actor)
        return changed["revision"]


async def test_published_dependencies_fixed_but_same_endpoint_credentials_rotate(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        identifier = claim.bundle["model"]["id"]
        await assets.update_model(
            identifier,
            UpdateModelConnectionCommand(
                expected_revision=1,
                model_ids=["fake", "new-model"],
                credential=ModelCredential(api_key="rotated-test-key"),
            ),
            actor,
        )
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        snapshot = await profiles.snapshot(profile, 1, actor)
        assert snapshot["model"]["revision"] == 1 and snapshot["model"]["model_ids"] == ["fake"]
        revision = await profiles.revision(profile, 1)
        assert revision.dependency_bindings == {"model_revision": 1, "mcp_revisions": {}}
    secret = await RuntimeAssetAccess(database, settings, claim).credential(
        identifier, "model", capability="fake"
    )
    assert secret["api_key"] == "rotated-test-key"
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_model(
            identifier,
            UpdateModelConnectionCommand(expected_revision=2, model_ids=["new-model"]),
            actor,
        )
    with pytest.raises(DomainError) as denied:
        await RuntimeAssetAccess(database, settings, claim).credential(
            identifier, "model", capability="fake"
        )
    assert denied.value.code == "ASSET_CAPABILITY_REVOKED"
    assert "rotated-test-key" not in str(denied.value)


async def test_thread_keeps_revision_until_explicit_adoption_and_cas(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment)
    revision = await new_revision(database, settings, actor, thread["profile_id"])
    command = AdoptProfileRevisionCommand(
        expected_profile_revision=1, revision=revision, reason="人工确认采用新版配置"
    )
    with pytest.raises(DomainError) as busy:
        await conversations.adopt_profile_revision(thread["id"], command, actor)
    assert busy.value.code == "THREAD_BUSY"
    # 发布后，已接受运行仍执行原 r1；随后新轮也默认 r1。
    await AgentWorker(
        database, settings, runtime, persistence, model_override=ScriptedModel()
    ).execute(accepted["id"])
    second = await conversations.send(
        thread["id"], SendMessageCommand(content="仍用旧配置", idempotency_key=new_id()), actor
    )
    assert second["profile_revision"] == 1
    await conversations.cancel(second["id"], actor)
    adopted = await conversations.adopt_profile_revision(thread["id"], command, actor)
    assert adopted["profile_revision"] == revision
    with pytest.raises(DomainError) as stale:
        await conversations.adopt_profile_revision(thread["id"], command, actor)
    assert stale.value.code == "THREAD_PROFILE_CONFLICT"
    third = await conversations.send(
        thread["id"], SendMessageCommand(content="明确用新配置", idempotency_key=new_id()), actor
    )
    assert third["profile_revision"] == revision
    async with database.sessions() as session:
        original = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert original.bundle["profile_revision"] == 1
        audits = (
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.resource_id == thread["id"],
                    AuditRecord.action == "agent.thread.profile.adopt",
                )
            )
        ).all()
        assert len(audits) == 1 and audits[0].payload["reason"] == command.reason


async def test_unpublished_adoption_and_implicit_debug_switch_rejected(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    revision = await new_revision(database, settings, actor, thread["profile_id"], publish=False)
    with pytest.raises(DomainError) as denied:
        await conversations.adopt_profile_revision(
            thread["id"],
            AdoptProfileRevisionCommand(
                expected_profile_revision=1, revision=revision, reason="未发布不可采用"
            ),
            actor,
        )
    assert denied.value.code == "AGENT_NOT_PUBLISHED"
    with pytest.raises(DomainError) as denied:
        await conversations.send(
            thread["id"],
            SendMessageCommand(
                content="调试新草稿", idempotency_key=new_id(), debug_revision=revision
            ),
            actor,
        )
    assert denied.value.code == "THREAD_PROFILE_CONFLICT"
    debug_thread = await conversations.create(
        CreateThreadCommand(profile_id=thread["profile_id"], debug_revision=revision), actor
    )
    debug_run = await conversations.send(
        debug_thread["id"],
        SendMessageCommand(content="明确调试", idempotency_key=new_id(), debug_revision=revision),
        actor,
    )
    assert debug_run["profile_revision"] == revision


async def test_unbound_thread_is_rejected_and_known_latest_unpinned_revision_can_be_adopted(
    environment,
):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    await new_revision(database, settings, actor, thread["profile_id"])
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        row.profile_revision = None  # 模拟迁移前旧会话，没有伪造绑定版本。
    with pytest.raises(DomainError) as missing:
        await conversations.send(thread["id"], SendMessageCommand(content="不自动追溯旧会话", idempotency_key=new_id()), actor)
    assert missing.value.code == "THREAD_PROFILE_REQUIRED"
    # 以下只核验一个已知最新格式的业务旧修订，不通过采用版本给未知会话补事实。
    async with database.sessions.begin() as session:
        known = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        known.profile_revision = 1
    async with database.sessions.begin() as session:
        old = await session.scalar(
            select(AgentProfileRevision).where(
                AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == thread["profile_id"]).scalar_subquery(),
                AgentProfileRevision.revision == 1,
            )
        )
        old.dependency_bindings = None  # 模拟迁移前已发布配置，保持历史未知。
    with pytest.raises(DomainError) as denied:
        await conversations.send(
            thread["id"],
            SendMessageCommand(content="不能假定依赖", idempotency_key=new_id()),
            actor,
        )
    assert denied.value.code == "AGENT_DEPENDENCIES_UNPINNED"
    await conversations.adopt_profile_revision(
        thread["id"],
        AdoptProfileRevisionCommand(
            expected_profile_revision=1, revision=2, reason="采用已迁移并发布的配置"
        ),
        actor,
    )
    assert (
        await conversations.send(
            thread["id"], SendMessageCommand(content="继续", idempotency_key=new_id()), actor
        )
    )["profile_revision"] == 2


@pytest.mark.parametrize(
    "field,value", [("base_url", "https://changed.invalid/v1"), ("provider", "openai-compatible")]
)
async def test_model_endpoint_identity_changes_block_before_network(
    environment, monkeypatch, field, value
):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted = await start(environment)
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        await AgentAssetService(session, settings).update_model(
            run.bundle["model"]["id"],
            UpdateModelConnectionCommand.model_validate({"expected_revision": 1, field: value,
                "credential": {"api_key": "replacement-test-key"}}),
            actor,
        )
    called = []

    def forbidden_model(*args, **kwargs):
        called.append(True)
        raise AssertionError("端点失效时不应创建模型传输")

    monkeypatch.setattr("agent_platform.adapters.agent_runtime.factory.ChatOpenAI", forbidden_model)
    await AgentWorker(database, settings, runtime, persistence).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["error"]["code"] == "ASSET_ENDPOINT_CHANGED"
    assert called == []


@pytest.mark.parametrize(
    "field,value", [("url", "https://changed.invalid/mcp"), ("transport", "sse")]
)
async def test_mcp_endpoint_identity_changes_block_before_network(
    environment, monkeypatch, field, value
):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, first = await start(environment)
    await conversations.cancel(first["id"], actor)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        mcp = await assets.create_mcp(
            MCPConnectionCommand(
                name="固定远端", url="https://original.invalid/mcp", allowed_tools=["read"]
            ),
            actor,
        )
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        config = AgentConfig.model_validate((await profiles.revision(profile, 1)).config)
        config.tools.mcp_connections = [MCPBinding(connection_id=mcp["id"], allowed_tools=["read"])]
        await profiles.update(
            profile.uid, UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        await profiles.publish(profile.uid, 2, actor)
    await conversations.adopt_profile_revision(
        thread["id"],
        AdoptProfileRevisionCommand(
            expected_profile_revision=1, revision=2, reason="明确采用远端工具配置"
        ),
        actor,
    )
    accepted = await conversations.send(
        thread["id"], SendMessageCommand(content="使用工具", idempotency_key=new_id()), actor
    )
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_mcp(
            mcp["id"],
            UpdateMCPConnectionCommand.model_validate({"expected_revision": 1, field: value}),
            actor,
        )
        profiles = AgentProfileService(session, settings)
        snapshot = await profiles.snapshot(
            await profiles.get(thread["profile_id"], actor), 2, actor
        )
        assert snapshot["mcps"][0]["revision"] == 1
    called = []

    async def forbidden_list(*args, **kwargs):
        called.append(True)
        raise AssertionError("端点失效时不应访问远端目录")

    monkeypatch.setattr(MCPRemoteClient, "list_tools", forbidden_list)
    await AgentWorker(
        database, settings, runtime, persistence, model_override=ScriptedModel()
    ).execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["error"]["code"] == "ASSET_ENDPOINT_CHANGED"
    assert called == []


async def test_unbound_empty_thread_requires_new_thread_but_fixed_latest_run_still_executes(environment):
    """迁移不凭最新配置伪造旧事实；已接受快照不依赖历史Profile清单回填。"""
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment)
    empty = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == empty["id"]))
        row.profile_revision = None
        old = await session.scalar(
            select(AgentProfileRevision).where(
                AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == thread["profile_id"]).scalar_subquery(),
                AgentProfileRevision.revision == 1,
            )
        )
        old.dependency_bindings = None
    with pytest.raises(DomainError) as denied:
        await conversations.send(
            empty["id"], SendMessageCommand(content="不可猜最新", idempotency_key=new_id()), actor
        )
    assert denied.value.code == "THREAD_PROFILE_REQUIRED"
    await AgentWorker(
        database, settings, runtime, persistence, model_override=ScriptedModel()
    ).execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"
    revision = await new_revision(database, settings, actor, thread["profile_id"])
    with pytest.raises(DomainError) as old_thread:
        await conversations.adopt_profile_revision(empty["id"], AdoptProfileRevisionCommand(
            expected_profile_revision=None, revision=revision, reason="未知旧会话不能补版本"), actor)
    assert old_thread.value.code == "THREAD_PROFILE_REQUIRED"
    fresh = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    assert fresh["profile_revision"] == revision


@pytest.mark.parametrize("had_context", [False, True])
async def test_old_message_digest_is_rejected_without_rewriting_previous_receipt(environment, had_context):
    from agent_platform.shared.json import digest

    database, _, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    command = SendMessageCommand(content="第一轮", idempotency_key="first")
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        # 两个真实历史时期都没有structured_input；不能用当前DTO新增默认值伪造旧摘要。
        excluded = {"structured_input"} if had_context else {"policy_context", "structured_input"}
        extension.input_digest = digest(command.model_dump(mode="json", exclude=excluded))
    with pytest.raises(DomainError) as conflict:
        await conversations.send(thread["id"], command, actor)
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    async with database.sessions() as session:
        previous = await extension_by_uid(session, accepted["id"])
        assert previous.input_digest == digest(command.model_dump(mode="json", exclude=excluded))
