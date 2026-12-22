"""真实分析数据库端到端验收：外部实例不得使用HTTP/SQL传输替身。

AGENT_PLATFORM_ANALYTICAL_SOURCES_FILE指向本机私有JSON，包含clickhouse/starrocks的config、
credential及已准备好的agent_platform_probe表；验证报告仅写公开编号、状态与输出。
"""

import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from test_core import core as core
from test_core import current_numeric_source_fixture

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture
def analytical_sources():
    """只从显式文件加载测试实例，缺失时跳过，不接触默认生产来源。"""
    value = os.environ.get("AGENT_PLATFORM_ANALYTICAL_SOURCES_FILE")
    if not value:
        pytest.skip("需要AGENT_PLATFORM_ANALYTICAL_SOURCES_FILE及真实ClickHouse/StarRocks测试实例")
    return json.loads(Path(value).read_text())


@pytest.mark.parametrize("kind", ["clickhouse", "starrocks"])
async def test_real_analytical_probe_and_workflow(core, analytical_sources, kind):
    """API登记/探针、秘密解析、真实Worker取数、转换/输出及持久化逐节点证据。"""
    database, settings, actor = core
    source = analytical_sources.get(kind)
    if source is None:
        pytest.skip(f"未配置真实{kind}实例")
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        created = await client.post("/admin/riskcenter/connections", json={
            "name": f"真实{kind}隔离验收", "kind": kind,
            "config": source["config"], "credential": source["credential"],
        })
        assert created.status_code == 201, created.text
        connection_id = created.json()["id"]
        probe = await client.post(f"/admin/riskcenter/connections/{connection_id}/test")
        assert probe.status_code == 200, probe.text
        assert probe.json()["status"] == "PASSED", probe.text
    async with database.sessions() as session:
        snapshot = await ConnectionService(session, settings).snapshot(connection_id, 1, actor)
    parameter = "{fixture_id:Int32}" if kind == "clickhouse" else ":fixture_id"
    query = (
        "SELECT amount, event_time, available_at, watermark FROM agent_platform_probe "
        f"WHERE fixture_id = {parameter} ORDER BY amount"
    )
    raw = current_numeric_source_fixture({
        "connections": {"db": snapshot.model_dump(mode="json")},
        "operations": {"lookup": {
            "connection_ref": "db", "query": query,
            "input_schema": {"type": "object", "properties": {"fixture_id": {"type": "integer"}}, "required": ["fixture_id"]},
            "outputs": {"amount": "rows.0.amount"},
        }},
        "graph": {"nodes": [
            {"id": "read", "kind": "data", "config": {"operation_ref": "lookup"}, "bindings": {"fixture_id": "request.fixture_id"}},
            {"id": "calculate", "kind": "aggregate", "config": {"expressions": {"total": "amount + 1"}}, "bindings": {"amount": "nodes.read.amount"}},
            {"id": "output", "kind": "output", "bindings": {"total": "nodes.calculate.total"}},
        ], "edges": []},
    })
    runtime = Runtime(database, settings)
    try:
        accepted = await RunService(database, settings).submit_generic(GenericRunCommand(
            kind="SIMULATION", request_id=new_id(), business_id="REAL-ANALYTICAL-VERIFY",
            scenario=f"real-{kind}", payload={"fixture_id": 1}, snapshot=raw,
        ), actor)
        await WorkerExecutor(database, settings, runtime).execute(accepted.uid, "SIMULATION")
        async with database.sessions() as session:
            run = await session.scalar(select(Run).where(Run.uid == accepted.uid))
            assert run.status == "SUCCEEDED", run.error
            assert run.result == {"total": source["expected_amount"] + 1}
            assert [item["node_id"] for item in run.trace] == ["read", "calculate", "output"]
            evidence = list((await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == run.id))).all())
            assert evidence, "真实取数应保存来源证据"
            report = {"kind": kind, "connection_id": connection_id, "run_id": run.uid,
                "probe": probe.json(), "status": run.status, "result": run.result,
                "trace": run.trace, "evidence_count": len(evidence)}
            target = os.environ.get("AGENT_PLATFORM_ANALYTICAL_REPORT_DIR")
            if target:
                path = Path(target)
                await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
                await asyncio.to_thread((path / f"{kind}.json").write_text, json.dumps(report, ensure_ascii=False, indent=2, default=str))
    finally:
        await runtime.close()


@pytest.mark.parametrize("kind", ["clickhouse", "starrocks"])
async def test_real_analytical_probe_rejects_wrong_password(core, analytical_sources, kind):
    """确认探针真的校验源端账号，错误密码不能被标为连通成功。"""
    database, settings, actor = core
    source = analytical_sources.get(kind)
    if source is None:
        pytest.skip(f"未配置真实{kind}实例")
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        response = await client.post("/admin/riskcenter/connections/test", json={
            "kind": kind, "config": source["config"],
            "credential": {**source["credential"], "password": new_id()},
        })
        assert response.status_code >= 400
        assert response.json().get("status") != "PASSED"


async def test_real_clickhouse_to_starrocks_workflow(core, analytical_sources):
    """同一流程跨两种真实数据库串行传值，检查来源快照和完整执行链。"""
    if not {"clickhouse", "starrocks"} <= analytical_sources.keys():
        pytest.skip("串联验证需要同时配置ClickHouse与StarRocks")
    database, settings, actor = core
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    connections = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        for kind in ("clickhouse", "starrocks"):
            source = analytical_sources[kind]
            response = await client.post("/admin/riskcenter/connections", json={
                "name": f"真实跨库串联{kind}", "kind": kind,
                "config": source["config"], "credential": source["credential"],
            })
            assert response.status_code == 201
            identifier = response.json()["id"]
            async with database.sessions() as session:
                snapshot = await ConnectionService(session, settings).snapshot(identifier, 1, actor)
                connections[kind] = snapshot.model_dump(mode="json")
    columns = "event_time, available_at, watermark"
    raw = current_numeric_source_fixture({
        "connections": connections,
        "operations": {
            "clickhouse": {"connection_ref": "clickhouse",
                "query": f"SELECT amount, {columns} FROM agent_platform_probe WHERE fixture_id = {{fixture_id:Int32}} ORDER BY amount",
                "outputs": {"amount": "rows.0.amount"}},
            "starrocks": {"connection_ref": "starrocks",
                "input_schema": {"type": "object", "properties": {
                    "fixture_id": {"type": "integer"},
                    "upstream": {"type": "integer", "x-feature-unit": "1"},
                }, "required": ["fixture_id", "upstream"]},
                "query": f"SELECT CAST(amount + :upstream AS INT) AS amount, {columns} FROM agent_platform_probe WHERE fixture_id = :fixture_id ORDER BY amount",
                "outputs": {"amount": "rows.0.amount"}},
        },
        "graph": {"nodes": [
            {"id": "clickhouse", "kind": "data", "config": {"operation_ref": "clickhouse"}, "bindings": {"fixture_id": "request.fixture_id"}},
            {"id": "starrocks", "kind": "data", "config": {"operation_ref": "starrocks"}, "bindings": {"fixture_id": "request.fixture_id", "upstream": "nodes.clickhouse.amount"}},
            {"id": "calculate", "kind": "aggregate", "config": {"expressions": {"total": "amount + 1"}}, "bindings": {"amount": "nodes.starrocks.amount"}},
            {"id": "output", "kind": "output", "bindings": {"total": "nodes.calculate.total"}},
        ], "edges": []},
    })
    runtime = Runtime(database, settings)
    try:
        accepted = await RunService(database, settings).submit_generic(GenericRunCommand(
            kind="SIMULATION", request_id=new_id(), business_id="REAL-CROSS-DATABASE-VERIFY",
            scenario="real-cross-database", payload={"fixture_id": 1}, snapshot=raw,
        ), actor)
        await WorkerExecutor(database, settings, runtime).execute(accepted.uid, "SIMULATION")
        async with database.sessions() as session:
            run = await session.scalar(select(Run).where(Run.uid == accepted.uid))
            assert run.status == "SUCCEEDED", run.error
            expected = analytical_sources["clickhouse"]["expected_amount"] + analytical_sources["starrocks"]["expected_amount"] + 1
            assert run.result == {"total": expected}
            assert [item["node_id"] for item in run.trace] == ["clickhouse", "starrocks", "calculate", "output"]
            evidence = list((await session.scalars(select(RunSnapshot).where(RunSnapshot.run_id == run.id))).all())
            assert len(evidence) == 2
            mapped = next(item for item in evidence if item.snapshot_key == run.trace[1]["evidence_key"])
            assert mapped.payload["input_digest"] == digest({
                "fixture_id": 1, "upstream": analytical_sources["clickhouse"]["expected_amount"],
            })
            target = os.environ.get("AGENT_PLATFORM_ANALYTICAL_REPORT_DIR")
            if target:
                path = Path(target)
                await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
                report = {"run_id": run.uid, "status": run.status, "result": run.result,
                    "trace": run.trace, "evidence_count": len(evidence)}
                await asyncio.to_thread((path / "cross-database.json").write_text, json.dumps(report, ensure_ascii=False, indent=2, default=str))
    finally:
        await runtime.close()
