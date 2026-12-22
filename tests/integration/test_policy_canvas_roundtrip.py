"""真实MySQL/HTTP验证画布删除组合线后的空边和空绑定持久保存，编译必填约束不变。"""

import os

import httpx
import pytest
from runtime_fixtures import human_access_token
from sqlalchemy.engine import make_url
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True, scope="module")
def explicit_qa_database() -> None:
    """HTTP夹具只允许显式导出的隔离QA，禁止回退读取日常.env。"""
    test_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if test_port is None:
        pytest.skip("需要显式设置隔离QA的AGENT_PLATFORM_TEST_MYSQL_PORT")
    assert os.environ.get("AGENT_PLATFORM_DATABASE_URL"), "禁止回退读取日常.env或默认业务库"
    url = make_url(Settings(_env_file=None).database_url)
    assert url.host == "127.0.0.1" and url.port == int(test_port) and url.port != 3306


def canvas_seed() -> PolicyBundle:
    """重现前端emptyBundle的同源控制边与result数据绑定，不假定二者独立显示。"""
    return PolicyBundle.model_validate({
        "schema_version": 2,
        "graph": {
            "nodes": [
                {"id": "request", "kind": "context", "config": {}, "bindings": {}},
                {"id": "output", "kind": "output", "config": {},
                 "bindings": {"result": "nodes.request"}},
            ],
            "edges": [{"source": "request", "target": "output"}],
        },
        "rules": {}, "operations": {}, "connections": {},
        "input_schema": {}, "output_schema": {},
    })


async def test_deleted_canvas_edge_and_binding_stay_empty_after_http_save_and_read(
    core: tuple[Database, Settings, Actor],
) -> None:
    """独占租户内经真实认证创建策略/草稿，再保存删除后的适配器载荷并重新读取。"""
    database, settings, actor = core
    assert settings.bootstrap_tenant_id == actor.tenant_id
    token = await human_access_token(database, settings, actor)
    app = create_app(settings)
    app.state.database = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        policy = await client.post(
            "/admin/riskcenter/policies", json={"name": "画布删除连线验收", "scenario": new_id()}
        )
        assert policy.status_code == 201
        created = await client.post(
            f"/admin/riskcenter/policies/{policy.json()['id']}/changes",
            json={"bundle": canvas_seed().model_dump(mode="json")},
        )
        assert created.status_code == 201
        original = created.json()
        bundle = PolicyBundle.model_validate(original["bundle"])
        output = next(node for node in bundle.graph.nodes if node.kind == NodeKind.OUTPUT)
        assert len(bundle.graph.edges) == 1
        assert output.bindings == {"result": "nodes.request"}

        # 修复后的画布适配器删除组合线时会同时清除这两种依赖。
        bundle.graph.edges.clear()
        output.bindings.clear()
        saved = await client.patch(
            f"/admin/riskcenter/changes/{original['id']}",
            json={"expected_revision": original["revision"], "bundle": bundle.model_dump(mode="json")},
        )
        assert saved.status_code == 200
        reread = await client.get(f"/admin/riskcenter/changes/{original['id']}")
        assert reread.status_code == 200
        assert saved.json()["revision"] == reread.json()["revision"] == original["revision"] + 1
        assert saved.json()["content_digest"] == reread.json()["content_digest"]
        for response in (saved, reread):
            persisted = PolicyBundle.model_validate(response.json()["bundle"])
            persisted_output = next(
                node for node in persisted.graph.nodes if node.kind == NodeKind.OUTPUT
            )
            assert persisted.graph.edges == []
            assert persisted_output.bindings == {}
            assert {node.id for node in persisted.graph.nodes} == {"request", "output"}


def test_disconnected_required_output_still_fails_compilation() -> None:
    """空绑定允许保存草稿；显式要求result时仍必须由完整编译拒绝。"""
    bundle = canvas_seed()
    output = next(node for node in bundle.graph.nodes if node.kind == NodeKind.OUTPUT)
    output.config.input_schema = {"type": "object", "required": ["result"]}
    bundle.graph.edges.clear()
    output.bindings.clear()
    with pytest.raises(DomainError) as missing:
        PolicyCompiler().compile(bundle)
    assert missing.value.code == "MISSING_BINDING"
