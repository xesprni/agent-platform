"""真实 MySQL 资产更新：CAS、不可变版本、启停、密钥与审计边界。"""
import asyncio

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start

from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    CreateSkillCommand,
    MCPConnectionCommand,
    MCPCredential,
    ModelCredential,
    SendMessageCommand,
    SkillBinding,
    UpdateAgentCommand,
    UpdateMCPConnectionCommand,
    UpdateModelConnectionCommand,
    UpdateSkillAssetCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


async def model_asset(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        identifier = run.bundle["model"]["id"]
    return conversations, thread, accepted, identifier


async def test_model_rotation_preserves_immutable_versions_and_never_exposes_secrets(environment):
    database, settings, _, _, actor = environment
    _, _, _, identifier = await model_asset(environment)
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        updated = await service.update_model(identifier, UpdateModelConnectionCommand(expected_revision=1,
            name="改名", base_url="https://new-model.invalid/v1", credential=ModelCredential(api_key="rotated-secret")), actor)
        assert updated["revision"] == 2 and updated["has_credential"] is True
        assert "credential" not in updated and "rotated-secret" not in str(updated)
        assert (await service.credential(identifier, AssetKinds.MODEL, actor))["api_key"] == "rotated-secret"
        await service.update_model(identifier, UpdateModelConnectionCommand(expected_revision=2, enabled=False, credential=None), actor)
        with pytest.raises(DomainError) as stopped:
            await service.credential(identifier, AssetKinds.MODEL, actor)
        assert stopped.value.code == "ASSET_DISABLED"
        await service.update_model(identifier, UpdateModelConnectionCommand(expected_revision=3, enabled=True), actor)
        assert (await service.credential(identifier, AssetKinds.MODEL, actor))["api_key"] == "rotated-secret"
        history = await service.versions(identifier, AssetKinds.MODEL, actor)
        assert history["items"][-1]["base_url"] == "https://model.invalid/v1"
        assert "rotated-secret" not in str(history) and "test-secret" not in str(history)
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.resource_id == identifier))).all()
        assert "rotated-secret" not in str([row.payload for row in audits])
        versions = (await session.scalars(select(AgentAssetRevision).where(AgentAssetRevision.asset_id == select(AgentAsset.id).where(AgentAsset.uid == identifier).scalar_subquery()))).all()
        assert [row.revision for row in versions] == [1, 2, 3, 4]
    with pytest.raises(ValidationError):
        UpdateModelConnectionCommand(expected_revision=4, credential={"api_key": ""})


async def test_asset_cas_concurrent_update_and_tenant_scope(environment):
    database, settings, _, _, actor = environment
    _, _, _, identifier = await model_asset(environment)

    async def update(name):
        async with database.sessions() as session:
            return await AgentAssetService(session, settings).update_model(identifier,
                UpdateModelConnectionCommand(expected_revision=1, name=name), actor)

    results = await asyncio.gather(update("编辑者甲"), update("编辑者乙"), return_exceptions=True)
    assert sum(isinstance(item, dict) for item in results) == 1
    failures = [item for item in results if isinstance(item, DomainError)]
    assert len(failures) == 1 and failures[0].code == "REVISION_CONFLICT"
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        with pytest.raises(DomainError) as denied:
            await service.update_model(identifier, UpdateModelConnectionCommand(expected_revision=2, enabled=False),
                                       actor.model_copy(update={"tenant_id": "other-tenant"}))
        assert denied.value.code == "ASSET_NOT_FOUND"
        with pytest.raises(DomainError) as permission:
            await service.update_model(identifier, UpdateModelConnectionCommand(expected_revision=2, enabled=False),
                                       actor.model_copy(update={"permissions": frozenset({"read"})}))
        assert permission.value.code == "FORBIDDEN"


async def test_mcp_token_rotation_and_capability_revocation(environment):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        asset = await service.create_mcp(MCPConnectionCommand(name="远端目录", url="https://mcp.invalid/mcp",
            allowed_tools=["read"], credential=MCPCredential(bearer_token="original-token")), actor)
        await service.update_mcp(asset["id"], UpdateMCPConnectionCommand(expected_revision=1,
            allowed_tools=[], credential=MCPCredential(bearer_token="rotated-token")), actor)
        assert (await service.credential(asset["id"], AssetKinds.MCP, actor))["bearer_token"] == "rotated-token"
        with pytest.raises(DomainError) as revoked:
            await service.credential(asset["id"], AssetKinds.MCP, actor, capability="read")
        assert revoked.value.code == "ASSET_CAPABILITY_REVOKED"
        assert "rotated-token" not in str(await service.versions(asset["id"], AssetKinds.MCP, actor))


async def test_skill_disabled_after_message_acceptance_stops_real_worker(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted, _ = await model_asset(environment)
    # 先释放首次运行，然后发布固定 Skill 的新 Profile 版本。
    await conversations.cancel(accepted["id"], actor)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        skill = await assets.create_skill(CreateSkillCommand(name="分析步骤", content="必须使用真实证据分析。"), actor)
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        from agent_platform.modules.agents.schemas import AgentConfig
        config = AgentConfig.model_validate((await profiles.revision(profile, 1)).config)
        config.skills = [SkillBinding(skill_id=skill["id"], revision=1)]
        await profiles.update(profile.uid, UpdateAgentCommand(expected_revision=1, config=config), actor)
        await profiles.publish(profile.uid, 2, actor)
    await conversations.adopt_profile_revision(thread["id"], AdoptProfileRevisionCommand(expected_profile_revision=1, revision=2, reason="明确采用新技能配置"), actor)
    message = await conversations.send(thread["id"], SendMessageCommand(content="使用已固定技能", idempotency_key="skill"), actor)
    async with database.sessions() as session:
        await AgentAssetService(session, settings).update_skill_asset(skill["id"],
            UpdateSkillAssetCommand(expected_revision=1, enabled=False, content="新版本不可替换已固定内容"), actor)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(message["id"])
    result = await conversations.get_run(message["id"], actor)
    assert result["status"] == "FAILED" and result["error"]["code"] == "ASSET_DISABLED", result
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        with pytest.raises(DomainError) as disabled:
            await profiles.snapshot(profile, 2, actor)
        assert disabled.value.code == "ASSET_DISABLED"
        original = await session.scalar(select(AgentAssetRevision).where(AgentAssetRevision.asset_id == select(AgentAsset.id).where(AgentAsset.uid == skill["id"]).scalar_subquery(), AgentAssetRevision.revision == 1))
        assert original.config["content"] == "必须使用真实证据分析。"
