"""真实MySQL文本包修订、投影、固定依赖和预算；仅本机隔离合成租户。"""
import asyncio
import os

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.engine import make_url
from test_agent_worker import start

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.models import (
    AgentAsset,
    AgentAssetRevision,
    AgentProfile,
    AgentProfileRevision,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentListQuery,
    CreateAgentCommand,
    CreateSkillCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    SkillBinding,
    UpdateAgentCommand,
    UpdateSkillAssetCommand,
)
from agent_platform.modules.agents.skill_package import SkillTextFile
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture(autouse=True)
def local_target_before_fixtures():
    url = make_url(Settings().database_url)
    assert url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


async def test_package_cas_exact_revisions_and_lightweight_directory(environment):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        created = await service.create_skill(CreateSkillCommand(name="多文件", content="固定入口",
            files=[SkillTextFile(path="refs/a.md", content="独有附件正文"), SkillTextFile(path="scripts/a.py", content="print('r1')")]), actor)
        first = await service.version_detail(created["id"], AssetKinds.SKILL, 1, actor)
        second = await service.update_skill_asset(created["id"], UpdateSkillAssetCommand(expected_revision=1,
            files=[SkillTextFile(path="refs/a.md", content="独有附件正文"), SkillTextFile(path="scripts/a.py", content="print('r2')")]), actor)
        assert second["content"] == "固定入口"
        exact = await service.version_detail(created["id"], AssetKinds.SKILL, 2, actor)
        assert first["digest"] != exact["digest"]
        assert first["config"]["files"][-1]["content"] == "print('r1')"
        assert exact["config"]["files"][-1]["content"] == "print('r2')"
        await service.update_skill_asset(created["id"], UpdateSkillAssetCommand(expected_revision=2, description="只改元数据"), actor)
        current = await service.describe(await service.get(created["id"], AssetKinds.SKILL, actor))
        assert current["files"] == second["files"]
        with pytest.raises(DomainError) as collision:
            await service.update_skill_asset(created["id"], UpdateSkillAssetCommand(expected_revision=3,
                files=[SkillTextFile(path="a", content=""), SkillTextFile(path="a/b", content="")]), actor)
        assert collision.value.code == "SKILL_PACKAGE_INVALID"
        await session.rollback()
        await service.update_skill_asset(created["id"], UpdateSkillAssetCommand(expected_revision=3, files=[]), actor)
        assert (await service.describe(await service.get(created["id"], AssetKinds.SKILL, actor)))["files"] == []

    async def update_name(name):
        async with database.sessions() as session:
            return await AgentAssetService(session, settings).update_skill_asset(created["id"], UpdateSkillAssetCommand(expected_revision=4, name=name), actor)

    replies = await asyncio.gather(update_name("并发甲"), update_name("并发乙"), return_exceptions=True)
    assert sum(isinstance(item, dict) for item in replies) == 1
    failures = [item for item in replies if isinstance(item, DomainError)]
    assert len(failures) == 1 and failures[0].code == "REVISION_CONFLICT"
    statements = []

    def count_queries(_connection, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", count_queries)
    try:
        async with database.sessions() as session:
            page = await AgentAssetService(session, settings).list(AssetKinds.SKILL, actor, 0, 25)
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", count_queries)
    assert len(statements) == 2
    assert page["total"] == 1 and page["items"][0]["file_count"] == 1
    assert page["items"][0]["total_bytes"] > 0
    assert "content" not in page["items"][0] and "files" not in page["items"][0]
    assert "独有附件正文" not in str(page)
    async with database.sessions() as session:
        service = AgentAssetService(session, settings)
        unchanged = await service.version_detail(created["id"], AssetKinds.SKILL, 1, actor)
        assert unchanged["digest"] == first["digest"] and unchanged["config"] == first["config"]
        with pytest.raises(DomainError) as foreign:
            await service.version_detail(created["id"], AssetKinds.SKILL, 1, actor.model_copy(update={"tenant_id": "other-skill-tenant"}))
        assert foreign.value.code == "ASSET_NOT_FOUND"


async def test_published_profile_fixes_entire_package_and_snapshot_budget(environment):
    database, settings, _, _, actor = environment
    conversations, thread, run = await start(environment)
    await conversations.cancel(run["id"], actor)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        skill = await assets.create_skill(CreateSkillCommand(name="版本固定", content="入口", files=[SkillTextFile(path="refs/a", content="r1固定")]), actor)
        profiles = AgentProfileService(session, settings)
        profile = await profiles.get(thread["profile_id"], actor)
        config = AgentConfig.model_validate((await profiles.revision(profile, 1)).config)
        config.skills = [SkillBinding(skill_id=skill["id"], revision=1)]
        await profiles.update(profile.uid, UpdateAgentCommand(expected_revision=1, config=config), actor)
        await profiles.publish(profile.uid, 2, actor)
        await assets.update_skill_asset(skill["id"], UpdateSkillAssetCommand(expected_revision=1, files=[SkillTextFile(path="refs/a", content="r2更新")]), actor)
        fixed = await profiles.snapshot(profile, 2, actor)
        assert fixed["skills"][0]["files"][0]["content"] == "r1固定"
        original = await session.scalar(select(AgentAssetRevision).where(AgentAssetRevision.asset_id == select(AgentAsset.id).where(AgentAsset.uid == skill["id"]).scalar_subquery(), AgentAssetRevision.revision == 1))
        assert original.config["files"][0]["content"] == "r1固定"

        model = await assets.create_model(ModelConnectionCommand(capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=True, top_p=True), name="预算模型", base_url="https://model.invalid/v1", model_ids=["fake"], credential=ModelCredential(api_key="unused")), actor)
        large_skill = await assets.create_skill(CreateSkillCommand(name="预算技能", content="x" * 4000), actor)
        limited = AgentProfileService(session, settings.model_copy(update={"payload_max_bytes": 4096}))
        draft = CreateAgentCommand(name="预算拒绝").config
        draft.model.connection_id = model["id"]
        draft.model.model_id = "fake"
        draft.skills = [SkillBinding(skill_id=large_skill["id"], revision=1)]
        large_profile = await limited.create(CreateAgentCommand(name="预算拒绝", config=draft), actor)
        with pytest.raises(DomainError) as overflow:
            await limited.publish(large_profile["id"], 1, actor)
        assert overflow.value.code == "PAYLOAD_TOO_LARGE"
        await session.rollback()
        assert (await limited.describe(await limited.get(large_profile["id"], actor)))["active_revision"] is None


async def test_mismatched_profile_column_cannot_be_saved_or_advertised_executable(environment):
    """损坏修订仍可查原文，但JSON为新格式不代表持久列也符合执行契约。"""
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        created = await service.create(CreateAgentCommand(name="异常标记合成对象"), actor)
        await session.execute(update(AgentProfileRevision).where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == created["id"]).scalar_subquery(), AgentProfileRevision.revision == 1).values(schema_version=1))
        await session.commit()
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        profile = await service.get(created["id"], actor)
        shown = await service.describe(profile)
        assert shown["execution_available"] is False and shown["config"] == created["config"]
        listing = await service.list(actor, AgentListQuery(limit=25))
        assert listing["items"][0]["execution_available"] is False
        with pytest.raises(DomainError) as mismatch:
            await service.update(profile.uid, UpdateAgentCommand(expected_revision=1, config=AgentConfig.model_validate(created["config"])), actor)
        assert mismatch.value.code == "AGENT_SCHEMA_MISMATCH"
        await session.rollback()
        assert (await service.describe(await service.get(created["id"], actor)))["revision"] == 1
