"""真实 ORM 资源投影：长历史分页、固定版本预览与本租户 Doris 授权目录。"""
import json
import os

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import human_access_token
from sqlalchemy import event, select
from sqlalchemy.engine import make_url
from test_agent_configuration import environment as environment

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.models import (
    AgentAsset,
    AgentAssetRevision,
    AgentProfile,
    AgentProfileRevision,
)
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.resources import AgentResourceService
from agent_platform.modules.agents.runtime_preview import AgentRuntimePreviewService
from agent_platform.modules.agents.schemas import (
    AgentListQuery,
    AssetVersionQuery,
    CreateAgentCommand,
    CreateSkillCommand,
    DorisResourceQuery,
    MCPBinding,
    MCPConnectionCommand,
    MCPCredential,
    ModelCatalogQuery,
    ModelConnectionCommand,
    ModelCredential,
    RuntimePreviewCommand,
    SkillBinding,
    UpdateAgentCommand,
)
from agent_platform.modules.connections.doris_models import DorisGrant
from agent_platform.modules.connections.models import Connection, ConnectionRevision
from agent_platform.modules.identity.schemas import Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def local_target_before_fixtures():
    url = make_url(Settings().database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


async def test_asset_metadata_pagination_and_explicit_body(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        skill = await assets.create_skill(
            CreateSkillCommand(name="固定正文", content="初始正文"), actor
        )
        skill_row = await assets.get(skill["id"], AssetKinds.SKILL, actor)
        for revision in range(2, 106):
            config = {"content": f"固定正文{revision}"}
            session.add(
                AgentAssetRevision(
                    asset_id=skill_row.id, revision=revision, config=config, digest=digest(config)
                )
            )
        await session.commit()
        page = await assets.version_options(
            skill["id"], AssetKinds.SKILL, AssetVersionQuery(offset=100, limit=3), actor
        )
        assert page["total"] == 105 and [item["revision"] for item in page["items"]] == [5, 4, 3]
        assert all("content" not in item and "config" not in item for item in page["items"])
        assert page["items"][0]["created_at"].endswith("+00:00")
        detail = await assets.version_detail(skill["id"], AssetKinds.SKILL, 1, actor)
        assert detail["config"] == {"content": "初始正文", "files": []}
        for missing_revision in (0, -1, 106):
            with pytest.raises(DomainError) as error:
                await assets.version_detail(skill["id"], AssetKinds.SKILL, missing_revision, actor)
            assert error.value.code == "ASSET_REVISION_NOT_FOUND"
        other = actor.model_copy(update={"tenant_id": "different"})
        with pytest.raises(DomainError):
            await assets.version_options(skill["id"], AssetKinds.SKILL, AssetVersionQuery(), other)


async def test_asset_metadata_http_is_one_narrow_authorized_query(environment):
    """真实 HTTP/ORM 证明轻量读取不载入正文或密钥，默认详情继续兼容。"""
    database, settings, actor = environment
    settings = settings.model_copy(update={"bootstrap_tenant_id": actor.tenant_id})
    reader = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="metadata-reader")
    )
    token = await human_access_token(database, settings, reader)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        skill = await assets.create_skill(
            CreateSkillCommand(name="离页技能", content="合成正文" * 10000), actor
        )
        model = await assets.create_model(
            ModelConnectionCommand(
                name="离页模型",
                base_url="https://never-contact.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="synthetic-never-expose"),
            ),
            actor,
        )
        mcp = await assets.create_mcp(
            MCPConnectionCommand(
                name="离页MCP", url="https://never-contact.invalid/mcp", allowed_tools=["echo"]
            ),
            actor,
        )
        for item in (skill, model, mcp):
            asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == item["id"]))
            asset.enabled = False
        await session.commit()
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + token},
        ) as client,
    ):
        statements = []

        def observe(connection, cursor, statement, parameters, context, executemany):
            if "agent_asset" in statement:
                statements.append(statement)

        engine = app.state.database.engine.sync_engine
        event.listen(engine, "before_cursor_execute", observe)
        try:
            for family, item in [
                ("skills", skill),
                ("model-connections", model),
                ("mcp-connections", mcp),
            ]:
                statements.clear()
                response = await client.get(f"/admin/riskcenter/{family}/{item['id']}?metadata_only=true")
                assert response.status_code == 200, response.text
                assert response.json() == {
                    "id": item["id"],
                    "name": item["name"],
                    "description": "",
                    "revision": 1,
                    "enabled": False,
                    "deleted_at": None,
                }
                assert len(statements) == 1
                assert "agent_asset_revision" not in statements[0]
                assert "encrypted_credential" not in statements[0]
                full = await client.get(f"/admin/riskcenter/{family}/{item['id']}")
                assert full.status_code == 200
                assert full.json().get("content") == item.get("content")
                assert "has_credential" in full.json()
            assert (
                await client.get(f"/admin/riskcenter/model-connections/{skill['id']}?metadata_only=true")
            ).status_code == 404
        finally:
            event.remove(engine, "before_cursor_execute", observe)
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        for kind, item in [
            (AssetKinds.SKILL, skill),
            (AssetKinds.MODEL, model),
            (AssetKinds.MCP, mcp),
        ]:
            for who, code in [
                (actor.model_copy(update={"tenant_id": "foreign"}), "ASSET_NOT_FOUND"),
                (actor.model_copy(update={"permissions": frozenset()}), "FORBIDDEN"),
            ]:
                with pytest.raises(DomainError) as error:
                    await assets.metadata(item["id"], kind, who)
                assert error.value.code == code


async def test_runtime_preview_and_mcp_catalog_are_registered_not_discovered(environment):
    database, settings, actor = environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        mcp = await assets.create_mcp(
            MCPConnectionCommand(
                name="登记不握手",
                url="https://never-contact.invalid/mcp",
                allowed_tools=["echo", "other"],
                credential=MCPCredential(bearer_token="secret-never-output"),
            ),
            actor,
        )
        skill = await assets.create_skill(
            CreateSkillCommand(name="有效Skill", content="固定正文"), actor
        )
        command = CreateAgentCommand(name="v4草稿")
        command.config.skills = [SkillBinding(skill_id=skill["id"], revision=1)]
        command.config.tools.mcp_connections = [
            MCPBinding(connection_id=mcp["id"], allowed_tools=["echo"])
        ]
        profile = await AgentProfileService(session, settings).create(command, actor)
        result = await AgentRuntimePreviewService(session, settings).preview(
            profile["id"], RuntimePreviewCommand(expected_revision=1, config=command.config), actor
        )
        assert (
            result["issues"] == [] and result["skills"][0]["runtime_name"] == f"skill-{skill['id']}"
        )
        assert result["mcp_connections"][0]["selection_source"] == "draft_current"
        assert result["memory"]["imports_legacy_experience"] is False
        catalog = await assets.mcp_catalog(
            mcp["id"], ModelCatalogQuery(revision=1, offset=1, limit=1), actor
        )
        assert (
            catalog["items"] == [{"name": "other"}]
            and catalog["total"] == 2
            and catalog["schema_discovery"] == "runtime"
        )
        assert "secret-never-output" not in json.dumps([result, catalog]) and "url" not in catalog
        with pytest.raises(DomainError) as error:
            await AgentRuntimePreviewService(session, settings).preview(
                profile["id"],
                RuntimePreviewCommand(expected_revision=2, config=command.config),
                actor,
            )
        assert error.value.code == "REVISION_CONFLICT"


async def test_doris_projection_uses_exact_revision_grant_and_hides_credentials(environment):
    database, _, actor = environment
    identifier = new_id()
    async with database.sessions.begin() as session:
        connection_row = Connection(
                uid=identifier,
                tenant_id=actor.tenant_id,
                name="登记Doris",
                kind="doris",
                active_revision=2,
                credential_ciphertext="never-read-ciphertext",
            )
        session.add(connection_row)
        await session.flush()
        for revision, db in [(1, "old_db"), (2, "new_db")]:
            session.add(
                ConnectionRevision(
                    tenant_id=actor.tenant_id,
                    connection_id=connection_row.id,
                    revision=revision,
                    config={"database": db, "host": "never-exposed-host"},
                )
            )
            session.add(
                DorisGrant(
                    tenant_id=actor.tenant_id,
                    connection_id=connection_row.id,
                    database_name=db,
                    tables={"events": ["id", "amount"]},
                    source_isolation="tenant_database",
                    enabled=True,
                )
            )
    editor = actor.model_copy(update={"permissions": frozenset({Permission.READ, Permission.EDIT})})
    async with database.sessions() as session:
        resources = AgentResourceService(session)
        current = await resources.doris(DorisResourceQuery(), editor)
        assert current["total"] == 1 and current["items"][0]["database"] == "new_db"
        assert not current["items"][0]["can_analyze"]
        old = await resources.doris(DorisResourceQuery(connection_id=connection_row.uid, revision=1), actor)
        assert old["items"][0]["database"] == "old_db" and old["items"][0]["can_analyze"]
        assert "never-" not in json.dumps([current, old])
        for query, who in [
            (DorisResourceQuery(connection_id=connection_row.uid, revision=999), actor),
            (
                DorisResourceQuery(connection_id=identifier),
                actor.model_copy(update={"tenant_id": "other"}),
            ),
        ]:
            with pytest.raises(DomainError) as error:
                await resources.doris(query, who)
            assert error.value.code == "AGENT_RESOURCE_NOT_FOUND"


@pytest.mark.parametrize("source_version", [2, 3])
async def test_legacy_revision_stays_raw_but_cannot_be_saved_as_new_protocol(environment, source_version):
    database, settings, actor = environment
    profile_id = new_id()
    raw = {"schema_version": source_version, "basic": {}, "prompt": {"protocol_version": 1}}
    original_digest = digest(raw)
    async with database.sessions.begin() as session:
        profile_row = AgentProfile(uid=profile_id, tenant_id=actor.tenant_id, owner_id=actor.internal_id,
            visibility="private", name="仅用于旧格式拒绝", revision=1)
        session.add(profile_row)
        await session.flush()
        session.add(AgentProfileRevision(profile_id=profile_row.id, revision=1, schema_version=source_version,
            config=raw, digest=original_digest, creator_id=actor.internal_id))
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        assert (await service.version(profile_id, 1, actor))["config"] == raw
        listing = await service.list(actor, AgentListQuery(limit=100))
        listed = next(item for item in listing["items"] if item["id"] == profile_id)
        assert listed["execution_available"] is False
        target = CreateAgentCommand(name="最新配置").config
        with pytest.raises(DomainError) as error:
            await service.update(profile_id, UpdateAgentCommand(expected_revision=1, config=target), actor)
        assert error.value.code == "AGENT_SCHEMA_UNSUPPORTED"
        await session.rollback()
        preserved = await service.version(profile_id, 1, actor)
        assert preserved["config"] == raw and preserved["digest"] == original_digest
