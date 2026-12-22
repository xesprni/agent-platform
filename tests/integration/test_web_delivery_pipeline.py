"""发布 Workflow -> 真实执行 -> MySQL 投递意图 -> 实际 HTTP/WS 接收确认。"""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria
from test_kafka_triggers import trigger_context as trigger_context
from websockets.asyncio.server import serve

from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.channels import DeliveryChannelReader
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


async def test_completed_workflow_delivers_http_and_websocket_with_real_receipts(trigger_context):
    database, settings, actor, _, _, _, _ = trigger_context
    received_http, received_ws = [], []

    async def http_handler(reader, writer):
        headers_raw = (await reader.readuntil(b"\r\n\r\n")).decode()
        headers = dict(
            line.split(": ", 1) for line in headers_raw.split("\r\n")[1:] if ": " in line
        )
        body = await reader.readexactly(int(headers.get("Content-Length", "0")))
        received_http.append((headers_raw.split("\r\n")[0], headers, json.loads(body)))
        status_line = b"503 Service Unavailable" if len(received_http) == 1 else b"202 Accepted"
        writer.write(
            b"HTTP/1.1 " + status_line + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def ws_handler(socket):
        payload = json.loads(await socket.recv())
        received_ws.append((socket.request.path, socket.request.headers, payload))
        await socket.send(json.dumps({"event_id": payload["event_id"], "status": "accepted"}))

    class ScopedSession(Session):
        """测试的全局领取只看当前随机租户，不与其他验收运行争抢。"""

    def scope(execution):
        if execution.is_select:
            execution.statement = execution.statement.options(
                with_loader_criteria(ResultDelivery, ResultDelivery.tenant_id == actor.tenant_id)
            )

    event.listen(ScopedSession, "do_orm_execute", scope)
    database.sessions = async_sessionmaker(
        database.engine,
        class_=AsyncSession,
        sync_session_class=ScopedSession,
        expire_on_commit=False,
    )
    server = await asyncio.start_server(http_handler, "127.0.0.1", 0)
    async with server, serve(ws_handler, "127.0.0.1", 0) as ws_server:
        http_port, ws_port = (
            server.sockets[0].getsockname()[1],
            ws_server.sockets[0].getsockname()[1],
        )
        async with database.sessions() as session:
            connections = ConnectionService(session, settings)
            refs = {}
            for kind, port in (("http", http_port), ("websocket", ws_port)):
                registered = await connections.create(
                    CreateConnectionCommand(
                        name=f"{kind}-target",
                        kind="http",
                        config=ConnectionConfig(base_url=f"http://127.0.0.1:{port}"),
                        credential=CredentialInput(
                            headers={"Authorization": "Bearer fixture-receiver"}
                        ),
                    ),
                    actor,
                )
                refs[kind] = (await connections.snapshot(registered["id"], 1, actor)).model_dump(
                    mode="json"
                )
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="外部结果投递验证", scenario=new_id()), actor
            )
            candidate = await rules.create(
                policy.uid,
                CreateChangeCommand(
                    bundle={
                        "schema_version": 2,
                        "graph": {
                            "nodes": [
                                {
                                    "id": "result",
                                    "kind": "output",
                                    "bindings": {"score": "request.score"},
                                }
                            ],
                            "edges": [],
                        },
                        "connections": refs,
                        "outputs": [
                            {"id": kind, "kind": kind, "connection_ref": kind, "path": "/results"}
                            for kind in refs
                        ],
                    }
                ),
                actor,
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(candidate.uid, revision, actor)
            await rules.submit_review(candidate.uid, revision, actor)
            await rules.approve(candidate.uid, revision, actor)
            await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
        catalog = DeliveryChannelReader(database)
        for kind in ("http", "websocket"):
            page = await catalog.list(kind, actor, limit=10, offset=0)
            assert page.total == 1 and page.items[0].policy_id == policy.uid
            assert page.items[0].destinations[0].target.endswith("/results")
            assert "fixture-receiver" not in page.model_dump_json()
            foreign = await catalog.list(
                kind, actor.model_copy(update={"tenant_id": "other"}), limit=10, offset=0
            )
            assert foreign.total == 0
        runs = RunService(database, settings)
        run = await runs.submit(
            EvaluationCommand(
                request_id=new_id(),
                business_id="external-delivery",
                scenario=policy.scenario,
                subject_id="subject",
                event_time=datetime.now(UTC),
                data={"score": 9},
            ),
            actor,
        )
        runtime = Runtime(database, settings)
        try:
            await WorkerExecutor(database, settings, runtime).execute(run.uid)
            finished = await runs.get(run.uid, actor)
            assert finished.status == "SUCCEEDED" and finished.result == {"score": 9}
            deliveries = DeliveryService(database)
            before = await deliveries.list(DeliveryQuery(run_id=run.uid), actor)
            assert before["total"] == 2 and all(
                item["status"] == "PENDING" for item in before["items"]
            )
            worker = DeliveryWorker(deliveries, runtime.pools)
            assert await worker.once()
            assert await worker.once()
            interim = await deliveries.list(DeliveryQuery(run_id=run.uid), actor)
            # HTTP 5xx is an uncertain external write. It must remain UNKNOWN
            # and never be resent automatically, while the WebSocket result is
            # confirmed as SENT.
            assert {item["status"] for item in interim["items"]} == {"SENT", "UNKNOWN"}
            async with database.sessions.begin() as session:
                retry = await session.scalar(
                    select(ResultDelivery).where(
                        ResultDelivery.run_id == run.id, ResultDelivery.kind == "http"
                    )
                )
                retry.next_attempt_at = utcnow() - timedelta(seconds=1)
            assert not await worker.once()
            after = await deliveries.list(DeliveryQuery(run_id=run.uid), actor)
            assert {item["status"] for item in after["items"]} == {"SENT", "UNKNOWN"}, [
                (item["kind"], item["status"], item["error_code"]) for item in after["items"]
            ]
            assert {item["kind"]: item["attempt"] for item in after["items"]} == {
                "http": 1,
                "websocket": 1,
            }
            for item in after["items"]:
                attempts = await deliveries.attempts(item["id"], actor, limit=10, offset=0)
                assert attempts["total"] == item["attempt"]
                if item["status"] == "SENT":
                    assert attempts["items"][0].receipt
        finally:
            await runtime.close()
    event.remove(ScopedSession, "do_orm_execute", scope)
    assert len(received_http) == 1 and len(received_ws) == 1
    assert received_http[0][0] == "POST /results HTTP/1.1"
    for _, headers, payload in received_http + received_ws:
        assert headers["Authorization"] == "Bearer fixture-receiver"
        assert payload["result"] == {"score": 9}
        assert payload["event_id"] == f"risk-result:{run.uid}"
