"""浏览器全链路的合成数据源；仅独立本机 Doris 和 HTTP，不使用业务数据。

启动前显式传入 AGENT_PLATFORM_TEST_DORIS_URL。服务创建随机只读 Doris 测试账号，仅可读
本次随机测试库；平台连接通过公开服务/ORM登记，绝不打印密码。正常退出清理
该测试库和账号，保留平台版本与运行证据。生成的 JSON 仅含非秘密连接快照。
"""
import asyncio
import json
import os
import secrets
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import asyncmy
from fastapi import FastAPI
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.schemas import PolicyBundle

OUTPUT = Path("artifacts/verification/browser-pipeline.json")


class BrowserSourceEvidence:
    """固定合成数据的显式时间与质量预算，不读取平台采集时刻。"""

    SAMPLE_TIME: Final = "2026-10-23T00:00:00Z"
    MAX_AGE_SECONDS: Final = 31536000

    @classmethod
    def feature(cls, unit: str, prefix: str) -> dict[str, JsonValue]:
        """SQL/HTTP原始响应必须实际返回这三个字段。"""
        return {
            "value_schema": {"type": "integer"}, "unit": unit,
            "window": {"kind": "none"}, "missing": "fail",
            "freshness": {"kind": "bounded", "max_age_seconds": cls.MAX_AGE_SECONDS},
            "temporal": {"kind": "source", "event_time_path": prefix + "event_time",
                         "available_at_path": prefix + "available_at", "watermark_path": prefix + "watermark"},
        }


def bundle(connections: dict) -> dict:
    """SQL与HTTP并行读取固定合成数据，声明每个消费字段的类型、单位和来源时间。"""
    rule = json.loads(Path("tests/fixtures/policy_bundle.json").read_text())["rules"]["review.json"]
    typed_score = {"type": "integer", "x-feature-unit": "score"}
    nodes = [
        {"id": "warehouse", "kind": "data", "config": {"operation_ref": "orders"}},
        {"id": "remote", "kind": "data", "config": {"operation_ref": "facts"}},
        {"id": "features", "kind": "feature", "bindings": {"count": "nodes.warehouse.count", "score": "nodes.remote.score"},
         "config": {"expressions": {"weighted": "count * 40 + score"},
                    "input_schema": {"type": "object", "properties": {
                        "count": {"type": "integer", "x-feature-unit": "count"}, "score": typed_score}},
                    "features": {"weighted": {"value_schema": {"type": "integer"}, "unit": "score",
                        "window": {"kind": "none"}, "missing": "fail",
                        "freshness": {"kind": "bounded", "max_age_seconds": BrowserSourceEvidence.MAX_AGE_SECONDS},
                        "temporal": {"kind": "derived", "from_bindings": ["count", "score"]}}}}},
        {"id": "amount_rule", "kind": "ruleset", "bindings": {"amount": "nodes.features.weighted"},
         "config": {"rule_ref": "amount.json", "input_schema": {"type": "object", "properties": {"amount": typed_score}}}},
        {"id": "source_rule", "kind": "ruleset", "bindings": {"amount": "nodes.remote.score"},
         "config": {"rule_ref": "source.json", "input_schema": {"type": "object", "properties": {"amount": typed_score}}}},
        {"id": "summary", "kind": "aggregate", "bindings": {"first": "nodes.amount_rule.decision", "second": "nodes.source_rule.decision"},
         "config": {"expressions": {"decision": 'first == "REVIEW" or second == "REVIEW" ? "REVIEW" : "PASS"'}}},
        {"id": "result", "kind": "output", "bindings": {"decision": "nodes.summary.decision", "score": "nodes.features.weighted"},
         "config": {"input_schema": {"type": "object", "properties": {"score": typed_score}}}},
    ]
    edges = [("warehouse", "features"), ("remote", "features"), ("features", "amount_rule"),
             ("remote", "source_rule"), ("amount_rule", "summary"), ("source_rule", "summary"), ("summary", "result")]
    sample_time = BrowserSourceEvidence.SAMPLE_TIME
    value = {"schema_version": 2, "graph": {"nodes": nodes, "edges": [{"source": a, "target": b} for a, b in edges]},
        "rules": {"amount.json": rule, "source.json": rule}, "connections": connections,
        "operations": {
            "orders": {"connection_ref": "warehouse", "query": (
                "SELECT count(*) AS order_count, "
                f"'{sample_time}' AS event_time, '{sample_time}' AS available_at, '{sample_time}' AS watermark FROM orders"),
                "outputs": {"count": "rows.0.order_count"},
                "features": {"count": BrowserSourceEvidence.feature("count", "rows.0.")}},
            "facts": {"connection_ref": "remote", "path": "/facts", "outputs": {"score": "score"},
                "features": {"score": BrowserSourceEvidence.feature("score", "metadata.")}}}}
    return PolicyBundle.model_validate(value).model_dump(mode="json")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """生命周期内只持有测试源；创建平台记录使用已有开发账号，不增加账号权限。"""
    source = make_url(os.environ["AGENT_PLATFORM_TEST_DORIS_URL"])
    admin = await asyncmy.connect(host=source.host, port=source.port or 9030,
        user=source.username, password=source.password or "", autocommit=True)
    suffix = secrets.token_hex(6)
    source_db, username, password = f"browser_{suffix}", f"browser_read_{suffix}", secrets.token_hex(24)
    settings = Settings()
    database = Database(settings)
    try:
        async with admin.cursor() as cursor:
            await cursor.execute(f"CREATE DATABASE `{source_db}`")
            await cursor.execute(f"CREATE TABLE `{source_db}`.orders (id BIGINT) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES ('replication_num'='1')")
            await cursor.execute(f"INSERT INTO `{source_db}`.orders VALUES (1),(2),(3)")
            await cursor.execute(f"CREATE USER '{username}' IDENTIFIED BY '{password}'")
            await cursor.execute(f"GRANT SELECT_PRIV ON `{source_db}`.* TO '{username}'")
        async with database.sessions() as session:
            identity = await session.scalar(select(Identity).where(Identity.tenant_id == settings.bootstrap_tenant_id,
                Identity.username == settings.bootstrap_username, Identity.enabled.is_(True)))
            if identity is None:
                raise RuntimeError("请先初始化已有开发账号")
            actor = Actor(id=identity.id, tenant_id=identity.tenant_id, username=identity.username,
                kind=identity.kind, permissions=frozenset(identity.permissions))
            service = ConnectionService(session, settings)
            sql = await service.create(CreateConnectionCommand(name=f"浏览器合成 Doris {suffix}", kind="doris",
                config={"host": source.host, "port": source.port or 9030, "database": source_db, "tls": False, "pool_size": 2},
                credential=CredentialInput(username=username, password=password)), actor)
            http = await service.create(CreateConnectionCommand(name=f"浏览器合成 HTTP {suffix}", kind="http",
                config={"base_url": "http://127.0.0.1:18082", "tls": False, "pool_size": 2}), actor)
            connections = {"warehouse": (await service.snapshot(sql["id"], 1, actor)).model_dump(mode="json"),
                "remote": (await service.snapshot(http["id"], 1, actor)).model_dump(mode="json")}
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(OUTPUT.write_text, json.dumps(await asyncio.to_thread(bundle, connections), ensure_ascii=False, indent=2) + "\n")
        print(f"合成数据源已启动，非秘密策略包：{OUTPUT}", flush=True)
        yield
    finally:
        async with admin.cursor() as cursor:
            await cursor.execute(f"DROP USER IF EXISTS '{username}'")
            await cursor.execute(f"DROP DATABASE IF EXISTS `{source_db}`")
        await admin.ensure_closed()
        await database.close()


app = FastAPI(title="浏览器验收合成数据源", lifespan=lifespan)


@app.get("/facts")
async def facts() -> dict[str, JsonValue]:
    """固定合成评分，明确不代表任何真实用户风险。"""
    return {"score": 20, "metadata": {"event_time": BrowserSourceEvidence.SAMPLE_TIME,
        "available_at": BrowserSourceEvidence.SAMPLE_TIME, "watermark": BrowserSourceEvidence.SAMPLE_TIME}}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=18082, log_level="warning", access_log=False)
