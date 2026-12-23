"""真实 MySQL 与本地接收端验证独立目标和运行接受时的配置快照。"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria
from test_kafka_triggers import trigger_context as trigger_context
from websockets.asyncio.server import serve

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import aware, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.directory import (
    ConnectionDirectoryQuery,
    ConnectionDirectoryReader,
)
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.destination_models import DeliveryDestinationVersion
from agent_platform.modules.deliveries.destination_schemas import (
    CreateDestinationCommand,
    UpdateDestinationCommand,
)
from agent_platform.modules.deliveries.destinations import DeliveryDestinationService
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


async def test_target_crud_credentials_cas_and_tenant_scope(trigger_context):
    database, settings, actor, *_, access_token = trigger_context
    service = DeliveryDestinationService(database, settings)
    for kind in ("kafka", "http", "websocket"):
        config = (
            {
                "kind": kind,
                "topic": "result-events",
                "kafka": {
                    "bootstrap_servers": ["127.0.0.1:29092"],
                    "security_protocol": "SASL_SSL",
                    "sasl_mechanism": "SCRAM-SHA-256",
                    "credential": {"username": "fixture-user", "password": "fixture-secret"},
                },
            }
            if kind == "kafka"
            else {
                "kind": kind,
                "url": f"{'https' if kind == 'http' else 'wss'}://example.com/results",
                "auth": {"mode": "bearer", "token": "fixture-secret"},
            }
        )
        command = CreateDestinationCommand(
            operation_id=UUID(new_id()), name=f"{kind}-target", configuration=config
        )
        row = await service.create(command, actor)
        assert row.authentication_configured and "fixture-secret" not in row.model_dump_json()
        async with database.sessions() as session:
            version = await session.scalar(
                select(DeliveryDestinationVersion)
                .where(
                    DeliveryDestinationVersion.tenant_id == actor.tenant_id,
                    DeliveryDestinationVersion.version == 1,
                )
                .order_by(DeliveryDestinationVersion.id.desc())
            )
            conn = await session.get(Connection, version.connection_id)
            assert conn.credential_ciphertext and "fixture-secret" not in conn.credential_ciphertext
            with pytest.raises(DomainError) as protected:
                await ConnectionService(session, settings).set_enabled(conn.uid, False, actor)
            assert protected.value.code == "DELIVERY_TARGET_MANAGED"
            assert (
                await ConnectionDirectoryReader(session).list(
                    ConnectionDirectoryQuery(category="http"), actor
                )
            ).total == 0
        with pytest.raises(DomainError) as forbidden:
            await service.state(
                row.id,
                1,
                actor.model_copy(update={"permissions": frozenset({"read"})}),
                enabled=False,
            )
        assert forbidden.value.status_code == 403
        with pytest.raises(DomainError) as foreign:
            await service.get(row.id, actor.model_copy(update={"tenant_id": "foreign"}))
        assert foreign.value.status_code == 404
        modified = command.model_dump(mode="json")
        modified.update(operation_id=new_id(), expected_revision=1)
        if kind == "kafka":
            modified["configuration"]["kafka"]["credential"] = None
        else:
            modified["configuration"]["auth"] = None
        row = await service.update(row.id, UpdateDestinationCommand.model_validate(modified), actor)
        assert row.active_version == 2 and row.authentication_configured
        with pytest.raises(DomainError) as conflict:
            await service.update(row.id, UpdateDestinationCommand.model_validate(modified), actor)
        assert conflict.value.code == "REVISION_CONFLICT"
        row = await service.state(row.id, 2, actor, delete=True)
        assert row.deleted_at and not row.enabled
        row = await service.state(row.id, 3, actor, restore=True)
        assert not row.deleted_at and not row.enabled and row.active_version == 2
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {access_token}"},
    ) as client:
        response = await client.get(
            "/admin/riskcenter/delivery-destinations", params={"kind": "http"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        history = await client.get(f"/admin/riskcenter/delivery-destinations/{row.id}/history")
        assert history.status_code == 200 and history.json()["total"] == 4
        assert "fixture-secret" not in history.text
        entries = history.json()["items"]
        assert all(entry["actor"] == actor.username for entry in entries)
        assert all(entry["created_at"].endswith("Z") for entry in entries)
        assert [entry["action"] for entry in entries] == [
            "delivery.destination.restore",
            "delivery.destination.delete",
            "delivery.destination.update",
            "delivery.destination.create",
        ]
        first_page = await client.get(
            f"/admin/riskcenter/delivery-destinations/{row.id}/history?limit=2"
        )
        second_page = await client.get(
            f"/admin/riskcenter/delivery-destinations/{row.id}/history?limit=2&offset=2"
        )
        assert [
            entry["id"] for entry in first_page.json()["items"] + second_page.json()["items"]
        ] == [entry["id"] for entry in entries]
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(
            update={"tenant_id": "foreign"}
        )
        assert (
            await client.get(f"/admin/riskcenter/delivery-destinations/{row.id}/history")
        ).status_code == 404


@pytest.mark.parametrize("kind", ["http", "websocket"])
async def test_accepted_run_freezes_target_and_credentials_before_update_and_disable(
    trigger_context, kind
):
    database, settings, actor, *_ = trigger_context
    received = []

    async def receiver(reader, writer):
        raw = (await reader.readuntil(b"\r\n\r\n")).decode()
        headers = dict(line.split(": ", 1) for line in raw.split("\r\n")[1:] if ": " in line)
        payload = json.loads(await reader.readexactly(int(headers.get("Content-Length", "0"))))
        received.append((raw.split("\r\n")[0], headers.get("Authorization"), payload))
        writer.write(b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    class ScopedSession(Session):
        pass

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

    async def ws_receiver(socket):
        payload = json.loads(await socket.recv())
        received.append(
            (f"WS {socket.request.path}", socket.request.headers.get("Authorization"), payload)
        )
        await socket.send(json.dumps({"event_id": payload["event_id"], "status": "accepted"}))

    from isolated_callback import callback_host

    host = callback_host()
    server = (
        await asyncio.start_server(receiver, host, 0)
        if kind == "http"
        else await serve(ws_receiver, host, 0)
    )
    async with server:
        port = server.sockets[0].getsockname()[1]
        targets = DeliveryDestinationService(database, settings)
        target = await targets.create(
            CreateDestinationCommand(
                operation_id=UUID(new_id()),
                name="回调目标",
                configuration={
                    "kind": kind,
                    "url": f"{'http' if kind == 'http' else 'ws'}://{host}:{port}/v1",
                    "auth": {"mode": "bearer", "token": "old-token"},
                },
            ),
            actor,
        )
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="引用目标的流程", scenario=new_id()), actor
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
                        "outputs": [{"id": "notify", "kind": kind, "destination_id": target.id}],
                    }
                ),
                actor,
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(candidate.uid, revision, actor)
            await rules.submit_review(candidate.uid, revision, actor)
            await rules.approve(candidate.uid, revision, actor)
            await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
        runs = RunService(database, settings)

        async def accept():
            return await runs.submit(
                EvaluationCommand(
                    request_id=new_id(),
                    business_id="target-qa",
                    scenario=policy.scenario,
                    subject_id="subject",
                    event_time=datetime.now(UTC),
                    data={"score": 9},
                ),
                actor,
            )

        first = await accept()
        assert first.delivery_snapshot["metadata"]["notify"]["destination_version"] == 1
        assert first.bundle["outputs"][0]["destination_id"] == target.id and not first.bundle.get(
            "connections"
        )
        assert first.bundle_digest == digest(first.bundle)
        target = await targets.update(
            target.id,
            UpdateDestinationCommand(
                operation_id=UUID(new_id()),
                expected_revision=1,
                name=target.name,
                configuration={
                    "kind": kind,
                    "url": f"{'http' if kind == 'http' else 'ws'}://{host}:{port}/v2",
                    "auth": {"mode": "bearer", "token": "new-token"},
                },
            ),
            actor,
        )
        second = await accept()
        assert second.delivery_snapshot["metadata"]["notify"]["destination_version"] == 2
        await targets.state(target.id, 2, actor, enabled=False)
        third = await accept()
        runtime = Runtime(database, settings)
        try:
            executor = WorkerExecutor(database, settings, runtime)
            for run in (first, second, third):
                await executor.execute(run.uid)
                assert (await runs.get(run.uid, actor)).status == "SUCCEEDED"
            deliveries = DeliveryService(database)
            worker = DeliveryWorker(deliveries, runtime.pools)
            assert await worker.once() and await worker.once()
            assert not await worker.once()
            for run in (first, second):
                records = await deliveries.list(DeliveryQuery(run_id=run.uid), actor)
                assert records["items"][0]["status"] == "SENT", records
            blocked = await deliveries.list(DeliveryQuery(run_id=third.uid), actor)
            assert (
                blocked["items"][0]["status"] == "FAILED"
                and blocked["items"][0]["error_code"] == "DESTINATION_DISABLED"
            )
            filtered = await deliveries.list(DeliveryQuery(destination_id=target.id), actor)
            assert filtered["total"] == 3
            assert all(item["policy_name"] == policy.name for item in filtered["items"])
            assert all("score" in item["message_preview"] for item in filtered["items"])
            assert sum(item["send_time"] is not None for item in filtered["items"]) == 2
            search = await deliveries.list(
                DeliveryQuery(
                    destination_id=target.id,
                    policy_id=policy.uid,
                    message="score",
                    start_at=aware(first.created_at) - timedelta(seconds=1),
                    end_at=datetime.now(UTC) + timedelta(seconds=1),
                ),
                actor,
            )
            assert search["total"] == 3
            assert (
                await deliveries.list(
                    DeliveryQuery(destination_id=target.id, message="does-not-exist"), actor
                )
            )["total"] == 0
            assert (
                await deliveries.list(DeliveryQuery(destination_id=target.id, message="%_"), actor)
            )["total"] == 0
            viewer = actor.model_copy(update={"permissions": frozenset({"read"})})
            summary_only = await deliveries.list(DeliveryQuery(destination_id=target.id), viewer)
            assert all(item["message_preview"] is None for item in summary_only["items"])
            with pytest.raises(DomainError) as denied:
                await deliveries.list(
                    DeliveryQuery(destination_id=target.id, message="score"), viewer
                )
            assert denied.value.status_code == 403
            with pytest.raises(DomainError) as invalid_time:
                await deliveries.list(
                    DeliveryQuery(
                        start_at=datetime.now(UTC), end_at=datetime.now(UTC) - timedelta(days=1)
                    ),
                    actor,
                )
            assert invalid_time.value.code == "INVALID_TIME_RANGE"
        finally:
            await runtime.close()
    event.remove(ScopedSession, "do_orm_execute", scope)
    assert {(line, auth) for line, auth, _ in received} == {
        ("POST /v1 HTTP/1.1" if kind == "http" else "WS /v1", "Bearer old-token"),
        ("POST /v2 HTTP/1.1" if kind == "http" else "WS /v2", "Bearer new-token"),
    }
