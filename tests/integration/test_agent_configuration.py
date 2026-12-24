"""真实 MySQL Agent 配置/资产、版本和会话接受的原子性验证。"""
import asyncio
import json
from datetime import timedelta
from pathlib import Path

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from scoped_sessions import tenant_scoped_scans
from sqlalchemy import select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentAsset, AgentMessage, AgentThread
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
    UpdateAgentCommand,
)
from agent_platform.modules.agents.writer import AgentWriterService
from agent_platform.modules.changes.models import Change, Review
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def environment():
    settings = Settings()
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id=f"agent-test-{new_id()}", username="agent-tester", permissions=frozenset(item.value for item in Permission)))
    yield database, settings, actor
    await database.close()


async def configured(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            capabilities=ModelCapabilities(
                streaming=True, structured_output=False, temperature=False, top_p=False
            ),
            name="测试模型",
            base_url="https://model.invalid/v1", model_ids=["test-model"], credential=ModelCredential(api_key="secret-test-value")), actor)
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id="test-model"))
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="决策助手", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
        return profile, model, config


async def test_draft_validation_and_encrypted_model_credentials(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        draft = await service.create(CreateAgentCommand(name="未完成草稿"), actor)
        with pytest.raises(DomainError, match="模型"):
            await service.publish(draft["id"], 1, actor)
    profile, model, config = await configured(environment)
    assert "credential" not in model and model["has_credential"]
    async with database.sessions() as session:
        row = await session.scalar(select(AgentAsset).where(AgentAsset.uid == model["id"]))
        assert "secret-test-value" not in row.encrypted_credential
        service = AgentProfileService(session, settings)
        saved = await service.update(profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor)
        assert saved["revision"] == 2 and saved["active_revision"] == 1
        with pytest.raises(DomainError, match="修改"):
            await service.update(profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor)


async def test_thread_idempotency_and_single_writer(environment):
    database, settings, actor = environment
    profile, _, _ = await configured(environment)
    service = ConversationService(database, settings)
    thread = await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    command = SendMessageCommand(content="分析风险", idempotency_key="message-1")
    first, second = await asyncio.gather(service.send(thread["id"], command, actor), service.send(thread["id"], command, actor))
    assert first["run_id"] == second["run_id"] and first["profile_revision"] == 1
    with pytest.raises(DomainError) as conflict:
        await service.send(thread["id"], SendMessageCommand(content="另一个请求", idempotency_key="message-2"), actor)
    assert conflict.value.code == "THREAD_BUSY"
    with pytest.raises(DomainError) as reused:
        await service.send(thread["id"], SendMessageCommand(content="修改内容", idempotency_key="message-1"), actor)
    assert reused.value.code == "IDEMPOTENCY_CONFLICT"
    other = actor.model_copy(update={"id": new_id(), "internal_id": -1})
    with pytest.raises(DomainError):
        await service.messages(thread["id"], other, 0, 30)
    async with database.sessions() as session:
        messages = (await session.scalars(select(AgentMessage).where(AgentMessage.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery()))).all()
        assert len(messages) == 1


async def test_publish_resume_rechecks_exact_review_facts(environment):
    """人工点击恢复不能接受拒绝记录、其他基线或被更换的检查报告。"""
    database, settings, actor = environment
    profile, _, config = await configured(environment)
    bundle = json.loads(await asyncio.to_thread(Path("tests/fixtures/policy_bundle.json").read_text))
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(CreatePolicyCommand(name="恢复审核验证", scenario="resume-check"), actor)
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle), actor)
        await rules.check(change.uid, CheckCommand(expected_revision=1), actor)
        await rules.submit_review(change.uid, RevisionCommand(expected_revision=1), actor)
        await rules.approve(change.uid, RevisionCommand(expected_revision=1), actor)
        change_id = change.uid
    service = ConversationService(database, settings)
    thread = await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await service.send(thread["id"], SendMessageCommand(content="发布候选", idempotency_key="approval"), actor)
    runs = RunService(database, settings)
    claim = await runs.claim(accepted["id"], kind="AGENT")
    assert claim is not None
    await AgentWriterService(database).begin(claim, config)
    await runs.pause(claim, {"interrupts": [{"action_requests": [{"name": "rules_publish", "args": {"change_id": change_id}}]}]})
    assert await AgentWriterService(database).confirm_stopped(claim)
    for field, invalid in (("decision", "REJECT"), ("base_version", 999), ("report_digest", "stale-report")):
        async with database.sessions.begin() as session:
            review = await session.scalar(select(Review).where(Review.change_id == select(Change.id).where(Change.uid == change_id).scalar_subquery()))
            original = getattr(review, field)
            setattr(review, field, invalid)
        with pytest.raises(DomainError) as error:
            await service.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
        assert error.value.code == "APPROVAL_REQUIRED"
        assert (await service.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
        async with database.sessions.begin() as session:
            review = await session.scalar(select(Review).where(Review.change_id == select(Change.id).where(Change.uid == change_id).scalar_subquery()))
            setattr(review, field, original)
    resumed = await service.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    assert resumed["status"] == "QUEUED" and resumed["writer_stopped"] is True


@pytest.fixture
async def isolated_terminal_scans(environment):
    """终态协调仍执行真实扫描，仅处理本测试可信租户。"""
    database, _, actor = environment
    with tenant_scoped_scans(database, actor.tenant_id):
        yield environment


@pytest.mark.parametrize("mode", ["waiting_cancel", "unclaimed_timeout", "unknown_writer"])
async def test_terminal_thread_release_requires_proof_of_no_writer(isolated_terminal_scans, mode):
    """等待态取消和未领取超时可继续对话，失联写入者不能靠终态被推断已退出。"""
    environment = isolated_terminal_scans
    database, settings, actor = environment
    profile, _, config = await configured(environment)
    service = ConversationService(database, settings)
    thread = await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await service.send(thread["id"], SendMessageCommand(content="测试占用", idempotency_key="first"), actor)
    runs = RunService(database, settings)
    if mode == "unclaimed_timeout":
        async with database.sessions.begin() as session:
            run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
            run.deadline = utcnow() - timedelta(seconds=1)
        await runs.dispatchable(kind="AGENT")
        await service.reconcile_terminal()
    else:
        claim = await runs.claim(accepted["id"], kind="AGENT")
        assert claim is not None
        await AgentWriterService(database).begin(claim, config)
        if mode == "waiting_cancel":
            await runs.pause(claim, {"interrupts": []})
            assert await AgentWriterService(database).confirm_stopped(claim)
        await service.cancel(accepted["id"], actor)
    command = SendMessageCommand(content="下一轮", idempotency_key="next")
    if mode == "unknown_writer":
        await service.reconcile_terminal()
        with pytest.raises(DomainError) as error:
            await service.send(thread["id"], command, actor)
        assert error.value.code == "THREAD_BUSY"
    else:
        next_run = await service.send(thread["id"], command, actor)
        assert next_run["id"] != accepted["id"] and next_run["status"] == "QUEUED"
