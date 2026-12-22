"""同一事务预读资产后，最终快照仍需读取已提交的软删事实。"""

import pytest
from test_agent_configuration import configured
from test_core import core as core

from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateSkillCommand,
    MCPBinding,
    MCPConnectionCommand,
    SkillBinding,
    UpdateAgentCommand,
)
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("kind", (AssetKinds.MODEL, AssetKinds.MCP, AssetKinds.SKILL))
async def test_snapshot_refreshes_preloaded_dependency_after_delete(core, kind):
    """使用随机租户及两个会话，防止identity map让最终锁内复核沿用旧实体。"""
    database, settings, actor = core
    profile, model, config = await configured(core)
    target_id = model["id"]
    revision = 1
    if kind != AssetKinds.MODEL:
        async with database.sessions() as configuring_session:
            assets = AgentAssetService(configuring_session, settings)
            if kind == AssetKinds.MCP:
                target = await assets.create_mcp(MCPConnectionCommand(
                    name="缓存复核MCP", url="https://never-contact.invalid/mcp", allowed_tools=["echo"]), actor)
                target_id = target["id"]
                config.tools.mcp_connections = [MCPBinding(connection_id=target_id, allowed_tools=["echo"])]
            else:
                target = await assets.create_skill(CreateSkillCommand(name="缓存复核Skill", content="# 合成资源"), actor)
                target_id = target["id"]
                config.skills = [SkillBinding(skill_id=target_id, revision=1)]
            profiles = AgentProfileService(configuring_session, settings)
            saved = await profiles.update(profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor)
            revision = saved["revision"]
            await profiles.publish(profile["id"], revision, actor)
    async with database.sessions() as accepting_session:
        profiles = AgentProfileService(accepting_session, settings)
        current = await profiles.get(profile["id"], actor)
        cached_asset = await profiles.assets.get(target_id, kind, actor)
        assert cached_asset.deleted_at is None
        async with database.sessions() as deleting_session:
            await AgentAssetService(deleting_session, settings).delete(
                target_id, kind,
                DeleteAssetCommand(expected_revision=1, reason="最终依赖复核隔离测试"), actor,
            )
        with pytest.raises(DomainError) as denied:
            await profiles.snapshot(current, revision, actor)
        assert denied.value.code == "ASSET_DELETED"
