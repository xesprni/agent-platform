"""真实MySQL验证目录软删：CAS/并发、历史不变及新接受拒绝，不操作既有租户。"""

import asyncio
from copy import deepcopy

import httpx
import pytest
from sqlalchemy import event, func, select
from test_agent_configuration import configured
from test_core import bundle, candidate, evaluation, published
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.management import AgentManagementService
from agent_platform.modules.agents.management_schemas import DeleteAgentCommand, DeleteAssetCommand
from agent_platform.modules.agents.models import AgentProfile, AgentRun, AgentThread
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentListQuery,
    CreateSkillCommand,
    CreateThreadCommand,
    MCPConnectionCommand,
    ModelConnectionCommand,
    ModelCredential,
    SendMessageCommand,
    UpdateSkillAssetCommand,
)
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    DeletePolicyCommand,
    PublishCommand,
    RevisionCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.models import PolicyVersion
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_policy_delete_keeps_history_and_idempotent_acceptance(core):
    database, settings, actor = core
    policy, publication = await published(core)
    command = evaluation(policy.scenario)
    runs = RunService(database, settings)
    accepted = await runs.submit(command, actor)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        draft = await rules.create(
            policy.uid, CreateChangeCommand(base_version=1, bundle=bundle(2)), actor
        )
        draft_id = draft.uid
        before_version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        frozen = deepcopy(before_version.bundle), before_version.content_digest
        with pytest.raises(DomainError) as stale:
            await rules.delete_policy(
                policy.uid,
                DeletePolicyCommand(expected_active_version=None, reason="隔离测试确认删除"),
                actor,
            )
        assert stale.value.code == "REVISION_CONFLICT"
        await session.rollback()
        removed = await rules.delete_policy(
            policy.uid,
            DeletePolicyCommand(expected_active_version=1, reason="隔离测试确认删除"),
            actor,
        )
        assert removed.deleted_at is not None and removed.active_version == 1
        timestamp = removed.deleted_at
        repeated = await rules.delete_policy(
            policy.uid,
            DeletePolicyCommand(expected_active_version=1, reason="隔离测试重复核验"),
            actor,
        )
        assert repeated.deleted_at == timestamp
        publication_change_uid = await session.scalar(
            select(Change.uid).where(Change.id == publication.change_id)
        )
        assert publication_change_uid is not None
        previous_publication = await rules.publish(
            publication_change_uid,
            PublishCommand(idempotency_key=publication.idempotency_key),
            actor,
        )
        assert previous_publication.id == publication.id
        assert (await rules.get(draft_id, actor)).revision == 1
        with pytest.raises(DomainError) as unavailable:
            await rules.save(
                draft_id, SaveChangeCommand(expected_revision=1, bundle=bundle(3)), actor
            )
        assert unavailable.value.code == "POLICY_DELETED"
    repeated_run = await runs.submit(command, actor)
    assert repeated_run.id == accepted.id
    with pytest.raises(DomainError) as new_run:
        await runs.submit(evaluation(policy.scenario), actor)
    assert new_run.value.code == "POLICY_DELETED"
    for kind in ("RULE", "SIMULATION", "REPLAY"):
        with pytest.raises(DomainError) as new_generic:
            await runs.submit_generic(
                GenericRunCommand(
                    business_id="validation-business"
                    if kind in {"RULE", "SIMULATION", "REPLAY"}
                    else None,
                    kind=kind,
                    scenario=policy.scenario,
                    request_id=new_id(),
                    payload={},
                    snapshot=frozen[0],
                    policy_id=policy.uid,
                    policy_version=publication.version,
                ),
                actor,
            )
        assert new_generic.value.code == "POLICY_DELETED"
    async with database.sessions() as session:
        unchanged = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        assert (unchanged.bundle, unchanged.content_digest) == frozen
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == 1
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(AuditRecord.resource_id == policy.uid, AuditRecord.action == "policy.delete")
            )
            == 1
        )
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        default = await client.get("/admin/riskcenter/policies")
        history = await client.get("/admin/riskcenter/policies?include_deleted=true")
        detail = await client.get(f"/admin/riskcenter/policies/{policy.uid}")
        assert default.json()["total"] == 0
        assert history.json()["total"] == 1
        assert detail.json()["deleted_at"] is not None
        missing_cas = await client.request(
            "DELETE", f"/admin/riskcenter/policies/{policy.uid}", json={"reason": "缺少显式可空指针"}
        )
        assert missing_cas.status_code == 422


async def test_publish_and_delete_are_serialized(core):
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor)

    async def publish():
        async with database.sessions() as session:
            try:
                return await RuleService(session, settings).publish(
                    change_id, PublishCommand(idempotency_key=new_id()), actor
                )
            except DomainError as error:
                return error

    async def remove():
        async with database.sessions() as session:
            try:
                return await RuleService(session, settings).delete_policy(
                    policy_id,
                    DeletePolicyCommand(expected_active_version=None, reason="并发删除隔离测试"),
                    actor,
                )
            except DomainError as error:
                return error

    publication, deletion = await asyncio.gather(publish(), remove())
    assert isinstance(publication, DomainError) != isinstance(deletion, DomainError)
    if isinstance(publication, DomainError):
        assert publication.code == "POLICY_DELETED"
    else:
        assert deletion.code == "REVISION_CONFLICT"


@pytest.mark.parametrize("kind", (AssetKinds.MODEL, AssetKinds.MCP, AssetKinds.SKILL))
async def test_asset_soft_delete_cas_isolation_history_and_single_audit(core, kind):
    database, settings, actor = core
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        if kind == AssetKinds.MODEL:
            asset = await service.create_model(
                ModelConnectionCommand(
                    name="隔离模型",
                    base_url="https://model.invalid/v1",
                    model_ids=["synthetic"],
                    credential=ModelCredential(api_key="synthetic-secret"),
                ),
                actor,
            )
        elif kind == AssetKinds.MCP:
            asset = await service.create_mcp(
                MCPConnectionCommand(name="隔离MCP", url="https://mcp.invalid/mcp"), actor
            )
        else:
            asset = await service.create_skill(
                CreateSkillCommand(name="隔离Skill", content="# 合成技能\n只用于测试。"), actor
            )
        before = await service.version_detail(asset["id"], kind, 1, actor)
        encrypted = (await service.get(asset["id"], kind, actor)).encrypted_credential
        foreign = actor.model_copy(update={"tenant_id": "other-" + new_id()})
        with pytest.raises(DomainError) as cross:
            await service.delete(
                asset["id"],
                kind,
                DeleteAssetCommand(expected_revision=1, reason="跨租户隔离测试"),
                foreign,
            )
        assert cross.value.status_code == 404
        with pytest.raises(DomainError) as stale:
            await service.delete(
                asset["id"],
                kind,
                DeleteAssetCommand(expected_revision=2, reason="过期修订隔离测试"),
                actor,
            )
        assert stale.value.code == "REVISION_CONFLICT"

    async def remove():
        async with database.sessions() as session:
            return await AgentAssetService(session, settings).delete(
                asset["id"],
                kind,
                DeleteAssetCommand(expected_revision=1, reason="并发确认软删除测试"),
                actor,
            )

    first, second = await asyncio.gather(remove(), remove())
    assert first["deleted_at"] == second["deleted_at"] and first["revision"] == 1
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        assert (await service.list(kind, actor, 0, 10))["total"] == 0
        assert (await service.list(kind, actor, 0, 10, include_deleted=True))["total"] == 1
        assert (await service.metadata(asset["id"], kind, actor))["deleted_at"] is not None
        assert await service.version_detail(asset["id"], kind, 1, actor) == before
        assert (await service.get(asset["id"], kind, actor)).encrypted_credential == encrypted
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.resource_id == asset["id"],
                    AuditRecord.action == f"agent_asset.{kind}.delete",
                )
            )
            == 1
        )
        with pytest.raises(DomainError) as denied:
            await service.credential(asset["id"], kind, actor)
        assert denied.value.code == "ASSET_DELETED"
        if kind == AssetKinds.SKILL:
            with pytest.raises(DomainError) as mutation:
                await service.update_skill_asset(
                    asset["id"], UpdateSkillAssetCommand(expected_revision=1, enabled=True), actor
                )
            assert mutation.value.code == "ASSET_DELETED"


async def test_agent_delete_keeps_busy_writer_and_history_cancel_available(core):
    database, settings, actor = core
    profile, _, _ = await configured(core)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    message = SendMessageCommand(content="隔离接受测试", idempotency_key="accepted")
    accepted = await conversations.send(thread["id"], message, actor)
    # 先由正式领取建立 attempt/fencing；仅从未领取的排队取消可以直接释放 thread。
    assert await RunService(database, settings).claim(accepted["run_id"], kind="AGENT") is not None
    async with database.sessions.begin() as session:
        extension = await session.scalar(
            select(AgentRun)
            .join(Run, Run.id == AgentRun.run_id)
            .where(Run.uid == accepted["run_id"])
        )
        extension.writer_stopped = False
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        history = await profiles.version(profile["id"], 1, actor)
        result = await AgentManagementService(session, settings).delete(
            profile["id"],
            DeleteAgentCommand(expected_revision=1, reason="隔离Agent软删除测试"),
            actor,
        )
        assert (
            result["deleted_at"] is not None
            and not result["enabled"]
            and not result["execution_available"]
        )
        assert await profiles.version(profile["id"], 1, actor) == history
        assert (await profiles.list(actor, AgentListQuery()))["total"] == 0
        assert (await profiles.list(actor, AgentListQuery(include_deleted=True)))["total"] == 1
        extension = await session.scalar(
            select(AgentRun)
            .join(Run, Run.id == AgentRun.run_id)
            .where(Run.uid == accepted["run_id"])
        )
        stored_thread = await session.scalar(
            select(AgentThread).where(AgentThread.uid == thread["id"])
        )
        assert not extension.writer_stopped and stored_thread.active_run_id == extension.run_id
        run = await session.scalar(select(Run).where(Run.uid == accepted["run_id"]))
        frozen_bundle = deepcopy(run.bundle)
    repeated = await conversations.send(thread["id"], message, actor)
    assert repeated["run_id"] == accepted["run_id"]
    assert (await conversations.messages(thread["id"], actor, 0, 10))["total"] == 1
    with pytest.raises(DomainError) as new_thread:
        await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    assert new_thread.value.code == "AGENT_DELETED"
    await conversations.cancel(accepted["run_id"], actor)
    async with database.sessions() as session:
        extension = await session.scalar(
            select(AgentRun)
            .join(Run, Run.id == AgentRun.run_id)
            .where(Run.uid == accepted["run_id"])
        )
        stored_thread = await session.scalar(
            select(AgentThread).where(AgentThread.uid == thread["id"])
        )
        assert not extension.writer_stopped and stored_thread.active_run_id == extension.run_id
        assert (
            await session.scalar(select(Run).where(Run.uid == accepted["run_id"]))
        ).bundle == frozen_bundle


async def test_deleted_policy_draft_rejects_check_without_writing(core):
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor)
    async with database.sessions() as session:
        service = RuleService(session, settings)
        draft = await service.create(
            policy_id, CreateChangeCommand(bundle=bundle(), base_version=None), actor
        )
        await service.delete_policy(
            policy_id,
            DeletePolicyCommand(expected_active_version=None, reason="删除未发布策略测试"),
            actor,
        )
        with pytest.raises(DomainError) as unavailable:
            await service.check(draft.uid, RevisionCommand(expected_revision=1), actor)
        assert unavailable.value.code == "POLICY_DELETED"
    async with database.sessions() as session:
        unchanged = await session.get(Change, draft.id)
        assert unchanged.revision == 1 and unchanged.check_report is None


async def test_delete_commit_failure_rolls_back_marker_and_audit_together(core):
    """提交失败不能留下只删元数据、丢失审计的半笔删除。"""
    database, settings, actor = core
    profile, _, _ = await configured(core)
    async with database.sessions() as session:

        def fail_before_commit(_):
            raise RuntimeError("合成提交失败")

        event.listen(session.sync_session, "before_commit", fail_before_commit, once=True)
        with pytest.raises(RuntimeError, match="合成提交失败"):
            await AgentManagementService(session, settings).delete(
                profile["id"],
                DeleteAgentCommand(expected_revision=1, reason="事务回滚隔离测试"),
                actor,
            )
    async with database.sessions() as session:
        row = await session.scalar(select(AgentProfile).where(AgentProfile.uid == profile["id"]))
        assert row.deleted_at is None and row.enabled and row.revision == row.active_revision == 1
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(AuditRecord.resource_id == row.uid, AuditRecord.action == "agent.delete")
            )
            == 0
        )
