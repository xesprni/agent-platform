"""首次HTTP接受关联持久化，重复幂等请求与非HTTP运行不会伪造来源。"""

import json
import logging

import httpx
import pytest
from runtime_fixtures import human_access_token
from sqlalchemy import select
from test_core import bundle as current_policy_fixture
from test_core import core as core
from test_core import evaluation, published

from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


async def test_http_run_keeps_first_server_trace_and_audit(core, caplog):
    database, settings, actor = core
    policy, _ = await published(core)
    key = {"api_key": await human_access_token(database, settings, actor)}
    app = create_app(settings)
    caplog.set_level(logging.INFO, logger="agent_platform.http")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={
                "Authorization": "Bearer " + str(key["api_key"]),
                "X-Trace-ID": "untrusted-value",
            },
        ) as client,
    ):
        payload = evaluation(policy.scenario).model_dump(mode="json")
        first = await client.post("/admin/riskcenter/risk/evaluations", json=payload)
        second = await client.post("/admin/riskcenter/risk/evaluations", json=payload)
        assert first.status_code == second.status_code == 202
        assert first.json()["id"] == second.json()["id"]
        accepted_trace = first.headers["x-trace-id"]
        assert first.json()["request_trace_id"] == accepted_trace
        assert second.json()["request_trace_id"] == accepted_trace
        assert second.headers["x-trace-id"] != accepted_trace
        detail = await client.get(f"/admin/riskcenter/runs/{first.json()['id']}")
        assert detail.json()["request_trace_id"] == accepted_trace
    async with database.sessions() as session:
        audits = (
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.resource_id == first.json()["id"],
                    AuditRecord.action == "run.accept",
                )
            )
        ).all()
    assert len(audits) == 1
    assert audits[0].payload["request_trace_id"] == accepted_trace
    records = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "agent_platform.http"
    ]
    assert records[0]["trace_id"] == accepted_trace
    assert "untrusted-value" not in caplog.text
    assert str(key["api_key"]) not in caplog.text
    claim = await RunService(database, settings).claim(first.json()["id"])
    assert claim is not None and claim.request_trace_id == accepted_trace


async def test_non_http_run_has_no_fabricated_request_trace(core):
    database, settings, actor = core
    run = await RunService(database, settings).submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            request_id=new_id(),
            scenario="no.http",
            payload={},
            snapshot=current_policy_fixture(),
        ),
        actor,
    )
    assert run.request_trace_id is None
