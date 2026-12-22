"""真实MySQL验证数据库/HTTP目录分组在分页前生效，旧资源与固定引用不变。"""

import httpx
import pytest
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    DeleteConnectionCommand,
)
from agent_platform.modules.connections.service import ConnectionService

pytestmark = pytest.mark.integration


async def test_categories_filter_total_page_soft_delete_and_keep_original_ids(core):
    database, settings, actor = core
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        ids = {}
        for kind in ("doris", "sql", "postgresql", "clickhouse", "starrocks", "redis", "kafka", "http"):
            config = (
                {"base_url": "https://example.invalid"}
                if kind == "http"
                else {
                    "kafka_bootstrap_servers": ["broker.example.invalid:9092"],
                    "kafka_security_protocol": "PLAINTEXT",
                }
                if kind == "kafka"
                else {
                    "host": "db.example.invalid",
                    "port": 9030,
                    **({"doris_version": 4} if kind == "doris" else {}),
                }
            )
            row = await service.create(
                CreateConnectionCommand(name=f"分组{kind}", kind=kind, config=config), actor
            )
            ids[kind] = row["id"]
        deleted = await service.create(
            CreateConnectionCommand(
                name="已删除HTTP",
                kind="http",
                config={"base_url": "https://deleted.example.invalid"},
            ),
            actor,
        )
        await service.delete(
            deleted["id"],
            DeleteConnectionCommand(expected_revision=1, reason="验证目录软删除隔离"),
            actor,
        )
    app = create_app(settings)
    app.state.database = database
    current = actor
    app.dependency_overrides[get_actor] = lambda: current
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        db = (
            await client.get("/admin/riskcenter/connections?category=database&limit=2&offset=1")
        ).json()
        assert db["total"] == 6 and len(db["items"]) == 2
        assert all(item["kind"] not in {"http", "kafka"} for item in db["items"])
        all_db = (await client.get("/admin/riskcenter/connections?category=database")).json()
        assert {item["kind"] for item in all_db["items"]} == {"sql", "doris", "postgresql", "clickhouse", "starrocks", "redis"}
        http = (await client.get("/admin/riskcenter/connections?category=http&limit=1")).json()
        assert http["total"] == 1 and http["items"][0]["id"] == ids["http"]
        assert "credential_ciphertext" not in str(http)
        inclusive = (
            await client.get("/admin/riskcenter/connections?category=http&include_deleted=true")
        ).json()
        assert inclusive["total"] == 2 and all(
            item["kind"] == "http" for item in inclusive["items"]
        )
        legacy = (await client.get("/admin/riskcenter/connections")).json()
        assert legacy["total"] == 8
        detail = (await client.get(f"/admin/riskcenter/connections/{ids['http']}")).json()
        assert detail["kind"] == "http" and detail["revision"] == 1
        assert (
            await client.get("/admin/riskcenter/connections?category=unknown")
        ).status_code == 422
        current = actor.model_copy(update={"tenant_id": new_id()})
        assert (await client.get("/admin/riskcenter/connections?category=http")).json()[
            "total"
        ] == 0
