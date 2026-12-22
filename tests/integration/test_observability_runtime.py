"""真实HTTP源及MySQL发布冲突的观测；只断言已接入指标，不把目录当完整O02。"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_core import candidate
from test_core import core as core
from test_http_source_failures import PublicFixtureCredentials

from agent_platform.adapters.connectors.base import FetchRequest
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.mcp.config import MCPSettings
from agent_platform.entrypoints.mcp.tools import MCPRuleTools
from agent_platform.modules.changes.schemas import PublishCommand
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics

pytestmark = pytest.mark.integration


async def test_actual_http_source_success_error_cancel_and_deadline_metrics():
    blocked = asyncio.Event()
    started = asyncio.Event()
    handlers = set()

    async def respond(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            path = header.split(b" ")[1]
            if path == b"/wait":
                started.set()
                await blocked.wait()
            status = 503 if path == b"/error" else 200
            body = b'{"value":3}'
            writer.write(
                f"HTTP/1.1 {status} Fixture\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            handlers.discard(task)

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    source = ConnectionSnapshot.model_validate(
        {
            "id": "private-connection",
            "revision": 1,
            "kind": "http",
            "config": {"base_url": f"http://127.0.0.1:{port}", "tls": False},
        }
    )
    context = ExecutionContext(
        tenant_id="private-tenant",
        actor_id="private-actor",
        run_id="private-run",
        attempt_token="private-token",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime.now(UTC),
    )
    metrics = ProcessMetrics(
        role=ProcessRole.WORKER,
        instrumented=frozenset(
            {MetricName.SOURCE_CALLS, MetricName.SOURCE_SECONDS, MetricName.POOL_WAIT_SECONDS}
        ),
    )
    pools = PoolRegistry(PublicFixtureCredentials(), metrics=metrics)
    connector = HTTPConnector(pools)

    def request(path):
        return FetchRequest(
            connection=source,
            operation=DataOperation(connection_ref=source.id, path=path),
            parameters={},
        )

    try:
        assert (await connector.fetch(request("/ok"), context)).value == {"value": 3}
        with pytest.raises(DomainError) as failure:
            await connector.fetch(request("/error"), context)
        assert failure.value.code == "SOURCE_UNAVAILABLE"
        task = asyncio.create_task(connector.fetch(request("/wait"), context))
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(DomainError) as failure:
            await connector.fetch(
                request("/wait"),
                replace(context, deadline=datetime.now(UTC) + timedelta(seconds=0.05)),
            )
        assert failure.value.code == "QUERY_TIMEOUT"
        snapshot = metrics.snapshot()
        assert {
            s.labels[-1]: s.total for s in snapshot.series if s.name == MetricName.SOURCE_CALLS
        } == {"success": 1, "error": 1, "cancelled": 2}
        assert all(
            s.count == sum(s.buckets)
            for s in snapshot.series
            if s.name == MetricName.SOURCE_SECONDS
        )
        assert "private-" not in snapshot.model_dump_json()
        assert pools.metrics()["leases"] == 0
    finally:
        blocked.set()
        server.close()
        await server.wait_closed()
        if handlers:
            await asyncio.wait_for(asyncio.gather(*tuple(handlers)), timeout=2)
        await pools.close()


async def test_api_and_mcp_publication_conflicts_use_runtime_recorder(core, monkeypatch):
    database, settings, actor = core
    policy_id, first = await candidate(database, settings, actor)
    _, second = await candidate(database, settings, actor, policy_id=policy_id)
    app = create_app(settings)

    async def identity():
        return actor

    app.dependency_overrides[get_actor] = identity
    async with app.router.lifespan_context(app):
        runtime = app.state.runtime
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            key = new_id()
            first_response = await client.post(
                f"/admin/riskcenter/changes/{first}/publish", json={"idempotency_key": key}
            )
            assert first_response.status_code == 200
            assert (
                await client.post(f"/admin/riskcenter/changes/{first}/publish", json={"idempotency_key": key})
            ).status_code == 200
            assert not runtime.metrics.snapshot().series
            conflict = await client.post(
                f"/admin/riskcenter/changes/{second}/publish", json={"idempotency_key": new_id()}
            )
            assert (
                conflict.status_code == 409
                and conflict.json()["error"]["code"] == "BASE_VERSION_CONFLICT"
            )
            conflict = await client.post(
                f"/admin/riskcenter/policies/{policy_id}/rollback",
                json={
                    "idempotency_key": new_id(),
                    "expected_version": 2,
                    "target_version": 1,
                    "reason": "合成指标验证回滚冲突",
                },
            )
            assert conflict.status_code == 409
        tools = MCPRuleTools(
            database, settings, MCPSettings(), runtime.policy_runner, metrics=runtime.metrics
        )

        async def mcp_identity(permission):
            return actor

        monkeypatch.setattr(tools.identity, "actor", mcp_identity)
        with pytest.raises(DomainError) as failure:
            await tools.publish(second, PublishCommand(idempotency_key=key))
        assert failure.value.code == "IDEMPOTENCY_CONFLICT"
        snapshot = runtime.metrics.snapshot()
        assert {(s.labels, s.total) for s in snapshot.series} == {
            (("publish", "base_version"), 1),
            (("rollback", "base_version"), 1),
            (("publish", "idempotency"), 1),
        }
        assert snapshot.role == ProcessRole.API
        assert actor.tenant_id not in snapshot.model_dump_json()
        assert MetricName.READY_UNCLAIMED_SAMPLE not in snapshot.instrumented
