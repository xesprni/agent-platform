"""真实 HTTP/MySQL 验证模型能力声明的保守缺省与不可变历史。

所有资产均来自随机测试租户，只登记合成端点，不调用任何模型供应商。
"""

import os
from collections.abc import AsyncIterator
from copy import deepcopy

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_agent_configuration import environment as environment

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.assets import AssetKinds
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture
def local_target_before_fixtures():
    """本组测试仅允许 AGENT_PLATFORM_TEST_MYSQL_PORT 显式指定的本机隔离业务库。"""
    target = make_url(Settings().database_url)
    assert target.host == "127.0.0.1" and target.port == int(os.environ["AGENT_PLATFORM_TEST_MYSQL_PORT"]) and not target.query


@pytest.fixture
async def model_api(local_target_before_fixtures, environment) -> AsyncIterator[tuple[httpx.AsyncClient, Database, Actor]]:
    """连接前核对本机目标；可信身份来自已有随机租户 fixture。"""
    database, settings, actor = environment
    target = make_url(settings.database_url)
    assert target.host == "127.0.0.1" and target.port == int(os.environ["AGENT_PLATFORM_TEST_MYSQL_PORT"]) and not target.query
    app = create_app(settings)

    async def current_actor() -> Actor:
        return actor

    app.dependency_overrides[get_actor] = current_actor
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        yield client, database, actor


@pytest.mark.parametrize("declaration", ["omitted", "empty", "partial", "per-model-empty"])
async def test_create_persists_only_explicit_model_capabilities(model_api, declaration):
    client, database, actor = model_api
    body = {
        "name": "未验证能力的合成端点",
        "base_url": "https://never-contact.invalid/v1",
        "model_ids": ["first", "second"],
        "credential": {"api_key": "synthetic-only-not-a-real-key"},
    }
    expected = {
        "streaming": False,
        "structured_output": False,
        "temperature": False,
        "top_p": False,
    }
    overrides = {}
    if declaration == "empty":
        body["capabilities"] = {}
    elif declaration == "partial":
        body["capabilities"] = {"streaming": True}
        body["model_capabilities"] = {"second": {"structured_output": True}}
        expected["streaming"] = True
        overrides = {"second": {**expected, "streaming": False, "structured_output": True}}
    elif declaration == "per-model-empty":
        body["model_capabilities"] = {"second": {}}
        overrides = {"second": dict(expected)}
    before = deepcopy(body)
    response = await client.post("/admin/riskcenter/model-connections", json=body)
    assert response.status_code == 201, response.text
    created = response.json()
    assert body == before
    assert created["capabilities"] == expected
    assert created["model_capabilities"] == overrides
    assert "credential" not in created and body["credential"]["api_key"] not in str(created)
    catalog = await client.get(f"/admin/riskcenter/model-connections/{created['id']}/catalog")
    assert catalog.status_code == 200, catalog.text
    assert [row["capabilities"] for row in catalog.json()["items"]] == [
        expected, overrides.get("second", expected)
    ]
    async with database.sessions() as session:
        asset = await session.scalar(select(AgentAsset).where(AgentAsset.uid == created["id"]))
        assert asset is not None
        saved = await session.scalar(
            select(AgentAssetRevision).where(
                AgentAssetRevision.asset_id == asset.id, AgentAssetRevision.revision == 1
            )
        )
        assert asset.tenant_id == actor.tenant_id
        assert saved.config["capabilities"] == expected
        assert saved.config["model_capabilities"] == overrides
        assert saved.digest == digest(saved.config)
        assert "synthetic-only-not-a-real-key" not in str(saved.config)


async def test_update_explicit_partial_group_closes_unspecified_capabilities(model_api):
    """嵌套 exclude_unset 不得剥掉显式组中补齐的 false 后再次采用旧读取缺省。"""
    client, database, _ = model_api
    verified = {
        "streaming": True,
        "structured_output": True,
        "temperature": True,
        "top_p": True,
    }
    response = await client.post(
        "/admin/riskcenter/model-connections",
        json={
            "name": "显式完整声明的合成资产",
            "base_url": "https://never-contact.invalid/v1",
            "model_ids": ["first", "second"],
            "capabilities": verified,
            "model_capabilities": {"second": verified},
            "credential": {"api_key": "synthetic-only"},
        },
    )
    assert response.status_code == 201, response.text
    identifier = response.json()["id"]
    expected = {
        "streaming": False,
        "structured_output": False,
        "temperature": False,
        "top_p": True,
    }
    selected = {**expected, "streaming": True, "top_p": False}
    patched = await client.patch(
        f"/admin/riskcenter/model-connections/{identifier}",
        json={
            "expected_revision": 1,
            "capabilities": {"top_p": True},
            "model_capabilities": {"second": {"streaming": True}},
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["capabilities"] == expected
    assert patched.json()["model_capabilities"] == {"second": selected}
    renamed = await client.patch(
        f"/admin/riskcenter/model-connections/{identifier}",
        json={"expected_revision": 2, "name": "不修改能力的重命名"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["capabilities"] == expected
    assert renamed.json()["model_capabilities"] == {"second": selected}
    catalog = await client.get(f"/admin/riskcenter/model-connections/{identifier}/catalog")
    assert catalog.status_code == 200, catalog.text
    assert [row["capabilities"] for row in catalog.json()["items"]] == [expected, selected]
    async with database.sessions() as session:
        revisions = (
            await session.scalars(
                select(AgentAssetRevision)
                .where(AgentAssetRevision.asset_id == select(AgentAsset.id)
                    .where(AgentAsset.uid == identifier).scalar_subquery())
                .order_by(AgentAssetRevision.revision)
            )
        ).all()
        assert len(revisions) == 3
        assert revisions[0].config["capabilities"] == verified
        assert revisions[0].config["model_capabilities"] == {"second": verified}
        assert all(row.digest == digest(row.config) for row in revisions)
        for saved in revisions[1:]:
            assert saved.config["capabilities"] == expected
            assert saved.config["model_capabilities"] == {"second": selected}


async def test_historical_partial_capabilities_keep_original_reading_and_digest(model_api):
    """直接建立原历史事实，证明读取和省略能力的编辑不回写旧配置。"""
    client, database, actor = model_api
    identifier = new_id()
    original = {
        "provider": "openai-compatible",
        "base_url": "https://never-contact.invalid/v1",
        "model_ids": ["first", "second"],
        "capabilities": {"structured_output": True},
        "model_capabilities": {"second": {"streaming": False}},
    }
    original_digest = digest(original)
    async with database.sessions.begin() as session:
        asset = AgentAsset(
            uid=identifier, tenant_id=actor.tenant_id, kind=AssetKinds.MODEL,
            name="历史原始能力声明", revision=1, enabled=True,
        )
        session.add(asset)
        await session.flush()
        session.add(
            AgentAssetRevision(
                asset_id=asset.id, revision=1, config=original, digest=original_digest
            )
        )
    catalog = await client.get(f"/admin/riskcenter/model-connections/{identifier}/catalog?revision=1")
    assert catalog.status_code == 200, catalog.text
    assert [row["capabilities"] for row in catalog.json()["items"]] == [
        {"streaming": True, "structured_output": True, "temperature": True, "top_p": True},
        {"streaming": False, "structured_output": False, "temperature": True, "top_p": True},
    ]
    renamed = await client.patch(
        f"/admin/riskcenter/model-connections/{identifier}",
        json={"expected_revision": 1, "name": "保留能力的历史重命名"},
    )
    assert renamed.status_code == 200, renamed.text
    history = await client.get(f"/admin/riskcenter/model-connections/{identifier}/versions/1")
    assert history.status_code == 200, history.text
    assert history.json()["config"] == original
    assert history.json()["digest"] == original_digest
    async with database.sessions() as session:
        rows = (
            await session.scalars(
                select(AgentAssetRevision).where(AgentAssetRevision.asset_id == asset.id)
            )
        ).all()
        assert len(rows) == 2
        assert all(row.config == original and row.digest == original_digest for row in rows)
