"""真实平台库与发布快照的知识授权回归；上游使用受限 REST 替身。"""

import json

import httpx
import pytest
from agent_run_fixtures import accepted_agent_run
from pydantic import SecretStr
from sqlalchemy import select
from test_core import core as core

from agent_platform.adapters.agent_runtime.knowledge import KnowledgeTool, KnowledgeTools
from agent_platform.adapters.knowledge.openviking import OpenViking
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import AgentConfig, UpdateAgentCommand
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.knowledge.resources import Document, account_for
from agent_platform.modules.knowledge.schemas import CreateBase, ExpectedRevision, UpdateBase
from agent_platform.modules.knowledge.spaces import SpaceService
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def store(core):
    """按真实协议返回身份、根目录与分层响应，不依赖真实模型。"""
    _, settings, actor = core
    config = settings.model_copy(
        update={
            "openviking_url": "http://127.0.0.1:1933",
            "openviking_api_key": SecretStr("unit-only"),
        }
    )

    def reply(request):
        path = request.url.path
        uri = request.url.params.get("uri")
        if path == "/ready":
            return httpx.Response(200, json={"status": "ready"})
        if path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "auth_mode": "api_key",
                    "account_id": account_for(actor.tenant_id),
                    "healthy": True,
                    "user_id": "platform",
                    "role": "user",
                },
            )
        if path.endswith("/mkdir"):
            result = {"uri": json.loads(request.content)["uri"]}
        elif path.endswith("/find"):
            body = json.loads(request.content)
            assert body["level"] == [0, 1] and body["read_content"] is False
            result = {
                "resources": [
                    {
                        "uri": body["target_uri"] + "/docs/.overview.md",
                        "context_type": "resource",
                        "level": 1,
                        "score": 0.8,
                        "abstract": "客服",
                    }
                ]
            }
        elif path.endswith("/stat"):
            if uri.endswith("/test.md"):
                return httpx.Response(404)
            result = {"uri": uri, "isDir": False}
        elif path.endswith("/temp_upload"):
            result = {"temp_file_id": "generated.md"}
        elif path.endswith("/resources"):
            result = {"root_uri": json.loads(request.content)["to"], "status": "success"}
        elif path.endswith("/ls"):
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "result": [{"uri": uri + "/docs", "isDir": True}],
                    "has_more": False,
                },
            )
        elif path.endswith("/fs"):
            result = {"uri": uri}
        else:
            assert path.endswith("/overview") or path.endswith("/read")
            result = "内容"
        return httpx.Response(200, json={"status": "ok", "result": result})

    adapter = OpenViking(config, transport=httpx.MockTransport(reply))
    yield adapter
    await adapter.close()


async def test_space_metadata_only_and_tenant_permissions(core, store):
    database, _, actor = core
    async with database.sessions() as session:
        service = SpaceService(session, store)
        space = await service.create(actor, CreateBase(name="知识库"))
        result = await service.upload(
            actor, space.id, Document(filename="test.md", content="仅上游可见")
        )
        assert result.state == "pending"
        revision = await session.scalar(
            select(AgentAssetRevision)
            .join(AgentAsset, AgentAsset.id == AgentAssetRevision.asset_id)
            .where(AgentAsset.uid == space.id)
        )
        assert "仅上游可见" not in str(revision.config) and "articles" not in revision.config
        assert (await service.list_spaces(actor, offset=0, limit=1)).total == 1
        foreign = actor.model_copy(update={"tenant_id": "different"})
        assert (await service.list_spaces(foreign, offset=0, limit=1)).total == 0
        with pytest.raises(DomainError) as denied:
            await service.detail(foreign, space.id)
        assert denied.value.status_code == 404
        readonly = actor.model_copy(
            update={"permissions": frozenset({Permission.READ}), "is_admin": False}
        )
        with pytest.raises(DomainError):
            await service.delete(readonly, space.id, ExpectedRevision(expected_revision=1))
        await service.delete(actor, space.id, ExpectedRevision(expected_revision=1))
        assert (await service.list_spaces(actor, offset=0, limit=1)).total == 0


async def test_agent_snapshot_progressive_access_and_live_revocation(core, store):
    database, settings, actor = core
    async with database.sessions() as session:
        service = SpaceService(session, store)
        first = await service.create(actor, CreateBase(name="问答"))
        other = await service.create(actor, CreateBase(name="操作"))
        config = AgentConfig()
        config.tools.knowledge_base_ids = [first.id]
        run = await accepted_agent_run(core, config, scenario="知识工具")
        claim = await RunService(database, settings).claim(run.uid, kind="AGENT")
        tools = KnowledgeTools(database, store, claim)
        assert {tool.name for tool in tools.build()} == set(KnowledgeTool)
        bound = {"base_id": first.id}
        assert (await tools.execute(KnowledgeTool.BROWSE, bound))["items"][0]["directory"]
        hit = (await tools.execute(KnowledgeTool.SEARCH, {**bound, "query": "客服"}))["items"][0]
        assert hit["uri"] == first.root + "/docs"
        for layer in ["L1", "L2"]:
            assert (
                await tools.execute(
                    KnowledgeTool.READ, {**bound, "path": "docs/file.md", "layer": layer}
                )
            )["text"] == "内容"
        with pytest.raises(DomainError):
            await tools.execute(KnowledgeTool.READ, {**bound, "path": other.root, "layer": "L2"})
        await service.update(actor, first.id, UpdateBase(enabled=False, expected_revision=1))
        with pytest.raises(DomainError):
            await tools.execute(KnowledgeTool.BROWSE, bound)
        await service.update(actor, first.id, UpdateBase(enabled=True, expected_revision=2))
        profiles = AgentProfileService(session, settings)
        revised = AgentConfigLoader.load(claim.bundle["config"]).config
        revised.tools.knowledge_base_ids = [other.id]
        profile = claim.bundle["profile_id"]
        await profiles.update(
            profile, UpdateAgentCommand(config=revised, expected_revision=1), actor
        )
        assert (await tools.execute(KnowledgeTool.BROWSE, bound))["items"]
        await profiles.publish(profile, 2, actor)
        for identifier in [first.id, other.id]:
            with pytest.raises(DomainError) as exc:
                await tools.execute(KnowledgeTool.BROWSE, {"base_id": identifier})
            assert exc.value.code == "KNOWLEDGE_SCOPE"


async def test_inflight_revocation_does_not_deliver_tool_result(core, store, monkeypatch):
    """上游处理时停用，工具返回前必须重新授权，不能向模型交付旧结果。"""
    database, settings, actor = core
    async with database.sessions() as session:
        space = await SpaceService(session, store).create(actor, CreateBase(name="撤权"))
    config = AgentConfig()
    config.tools.knowledge_base_ids = [space.id]
    run = await accepted_agent_run(core, config, scenario="进行中撤权")
    claim = await RunService(database, settings).claim(run.uid, kind="AGENT")
    browse = store.browse

    async def pause_before_return(library, query):
        listing = await browse(library, query)
        async with database.sessions() as session:
            await SpaceService(session, store).update(
                actor, space.id, UpdateBase(enabled=False, expected_revision=1)
            )
        return listing

    monkeypatch.setattr(store, "browse", pause_before_return)
    sdk_tool = next(
        tool
        for tool in KnowledgeTools(database, store, claim).build()
        if tool.name == KnowledgeTool.BROWSE
    )
    with pytest.raises(DomainError) as denied:
        await sdk_tool.ainvoke({"base_id": space.id})
    assert denied.value.code == "KNOWLEDGE_SCOPE"
