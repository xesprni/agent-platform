"""真实MySQL/本机HTTP验证发现、事务外探测和私人执行回执读取。

回执读取用例以ORM登记已观察事实，只验证投影与范围；不宣称实际源端SQL已执行。
"""

import asyncio
import os
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import timedelta

import httpx
import pytest
from agent_run_fixtures import accepted_agent_run
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select, update
from sqlalchemy.engine import make_url

from agent_platform.api.connections.router import router
from agent_platform.api.dependencies import get_actor, get_session, get_settings
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.agents.models import AgentRun, AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tools.connections import (
    CONNECTION_TOOL_SCHEMAS,
    AgentConnectionGateway,
)
from agent_platform.modules.agents.tools.database_receipts import (
    DATABASE_RECEIPT_TOOL_SCHEMAS,
    AgentDatabaseReceiptGateway,
)
from agent_platform.modules.connections.directory import (
    ConnectionDirectoryEntry,
    ConnectionDirectoryPage,
)
from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
from agent_platform.modules.connections.execution_schemas import ExecutionReceiptStatus
from agent_platform.modules.connections.inspection import (
    ConnectionInspectionQuery,
    ConnectionInspectionService,
)
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.schemas import (
    CreateConnectionCommand,
    CredentialInput,
    RotateCredentialCommand,
)
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass(frozen=True, kw_only=True)
class ConnectionCase:
    """仅操作本例随机租户、固定Profile及本机专属HTTP服务。"""

    database: Database
    settings: Settings = field(repr=False)
    actor: Actor
    config: AgentConfig
    claim: RunClaim
    http_id: str
    sql_id: str
    outside_id: str
    entered: asyncio.Event
    release: asyncio.Event
    requests: list[bytes]

    async def call(self, name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await AgentConnectionGateway(self.database, self.settings).run(
            name,
            arguments,
            call_id,
            self.claim,
            self.config,
        )

    async def receipt(self, name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await AgentDatabaseReceiptGateway(self.database, self.settings).run(
            name,
            arguments,
            call_id,
            self.claim,
            self.config,
        )


@pytest.fixture
async def connection_case(request):
    settings = Settings()
    url = make_url(settings.database_url)
    assert (
        url.drivername == "mysql+asyncmy"
        and url.host == "127.0.0.1"
        and url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
    )
    database = Database(settings)
    actor = await persisted_actor(
        database,
        ActorFixtureOptions(tenant_id=f"connection-tool-{new_id()}", username="connection-tool"),
    )
    entered, release = asyncio.Event(), asyncio.Event()
    release.set()
    requests = []

    async def respond(reader, writer):
        try:
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            requests.append(request.split(b"\r\n", 1)[0])
            entered.set()
            await asyncio.wait_for(release.wait(), 5)
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with database.sessions() as session:
            service = ConnectionService(session, settings)
            http = await service.create(
                CreateConnectionCommand(
                    name="allowed-http",
                    kind="http",
                    config=ConnectionConfig(base_url=f"http://127.0.0.1:{port}"),
                    credential=CredentialInput(
                        headers={"Authorization": "Bearer private-synthetic"}
                    ),
                ),
                actor,
            )
            sql = await service.create(
                CreateConnectionCommand(
                    name="allowed-account",
                    kind="sql",
                    config=ConnectionConfig(host="never-contact.invalid", port=3306),
                    credential=CredentialInput(username="account", password="private-synthetic"),
                ),
                actor,
            )
            outside = await service.create(
                CreateConnectionCommand(
                    name="outside",
                    kind="sql",
                    config=ConnectionConfig(host="never-contact.invalid", port=3306),
                ),
                actor,
            )
        config = AgentConfig(
            tools=ScopedToolOptions(
                builtin=[*CONNECTION_TOOL_SCHEMAS, *DATABASE_RECEIPT_TOOL_SCHEMAS],
                database_connections=[
                    DatabaseExecutionBinding(
                        binding_protocol_version=1,
                        access_mode="database_account",
                        connection_id=sql["id"],
                        revision=1,
                    )
                ],
            ),
            permissions=ResourcePermissions(connection_ids=[http["id"], sql["id"]]),
        )
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        if hasattr(request, "param"):
            config.execution.timeout_seconds = request.param
        parent = await accepted_agent_run(
            (database, settings, actor), config, scenario="connection-tools"
        )
        claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        yield ConnectionCase(
            database=database,
            settings=settings,
            actor=actor,
            config=config,
            claim=claim,
            http_id=http["id"],
            sql_id=sql["id"],
            outside_id=outside["id"],
            entered=entered,
            release=release,
            requests=requests,
        )
    finally:
        release.set()
        server.close()
        await server.wait_closed()
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False)
            )
        await database.close()


async def test_directory_is_scoped_before_page_and_never_returns_credentials(connection_case):
    case = connection_case
    page = await case.call("connections.list", {"limit": 1}, "page")
    assert page["total"] == 2 and len(page["items"]) == 1
    assert page["items"][0]["id"] != case.outside_id
    next_page = await case.call("connections.list", {"limit": 1, "offset": 1}, "next-page")
    items = {item["id"]: item for item in [*page["items"], *next_page["items"]]}
    assert set(items) == {case.http_id, case.sql_id}
    assert items[case.sql_id]["database_execution_binding"]["bound_in_run"] is True
    assert items[case.sql_id]["database_execution_binding"]["revision"] == 1
    assert items[case.http_id]["database_execution_binding"]["bound_in_run"] is False
    assert items[case.http_id]["database_execution_binding"]["revision"] is None
    assert all("不等于已绑定" in item["database_execution_binding"]["notice"] for item in items.values())
    detail = await case.call(
        "connections.get", {"connection_id": case.http_id, "revision": 1}, "get"
    )
    assert detail["revision"] == 1
    assert detail["database_execution_binding"] == items[case.http_id]["database_execution_binding"]
    assert "private-synthetic" not in str(page) + str(detail)
    assert not case.requests
    with pytest.raises(DomainError) as missing:
        await case.call(
            "connections.get", {"connection_id": case.http_id, "revision": 999}, "missing"
        )
    assert missing.value.code == "CONNECTION_REVISION_NOT_FOUND"
    widened = case.config.model_copy(deep=True)
    widened.permissions.connection_ids.append(case.outside_id)
    with pytest.raises(DomainError) as denied:
        await AgentConnectionGateway(case.database, case.settings).run(
            "connections.get", {"connection_id": case.outside_id}, "wide", case.claim, widened
        )
    assert denied.value.code == "CONNECTION_SCOPE_FORBIDDEN"
    narrowed = case.config.model_copy(deep=True)
    narrowed.permissions.connection_ids = [case.sql_id]
    with pytest.raises(DomainError):
        await AgentConnectionGateway(case.database, case.settings).run(
            "connections.list", {"limit": 1}, "page", case.claim, narrowed
        )


async def test_binding_projection_preserves_legacy_receipts_and_cannot_expand_scope(connection_case):
    case = connection_case
    arguments = {"limit": 2}
    first = await case.call("connections.list", arguments, "original-page")
    detail = await case.call("connections.get", {"connection_id": case.sql_id}, "original-detail")
    async with case.database.sessions.begin() as session:
        row = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id,
            AgentToolReceipt.tool_call_id == "original-page"))
        original = deepcopy(row.result)
        assert ConnectionDirectoryPage.model_validate(original).total == 2
        assert all("database_execution_binding" not in item for item in original["items"])
        # 显式构造旧格式回执：复用它时只返回新投影，原始JSON不被回填。
        session.add(AgentToolReceipt(run_id=row.run_id, tool_call_id="legacy-page",
                                    input_digest=row.input_digest, result=deepcopy(original)))
        detail_row = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id,
            AgentToolReceipt.tool_call_id == "original-detail"))
        assert ConnectionDirectoryEntry.model_validate(detail_row.result).id == case.sql_id
        session.add(AgentToolReceipt(run_id=detail_row.run_id, tool_call_id="legacy-detail",
            input_digest=detail_row.input_digest, result=deepcopy(detail_row.result)))
    assert await case.call("connections.list", arguments, "legacy-page") == first
    assert await case.call("connections.get", {"connection_id": case.sql_id}, "legacy-detail") == detail

    widened = case.config.model_copy(deep=True)
    widened.tools.database_connections.append(DatabaseExecutionBinding(
        binding_protocol_version=1, access_mode="database_account", connection_id=case.http_id,
        revision=1))
    gateway = AgentConnectionGateway(case.database, case.settings)
    effective = await gateway.run("connections.list", arguments, "widened-binding", case.claim, widened)
    http_entry = next(item for item in effective["items"] if item["id"] == case.http_id)
    assert http_entry["database_execution_binding"]["bound_in_run"] is False

    narrowed = case.config.model_copy(deep=True)
    narrowed.permissions.connection_ids = [case.sql_id]
    narrowed.tools.database_connections = []
    current = await gateway.run("connections.list", arguments, "narrowed-page", case.claim, narrowed)
    assert current["total"] == 1 and current["items"][0]["id"] == case.sql_id
    assert current["items"][0]["database_execution_binding"]["bound_in_run"] is False
    assert current["items"][0]["database_execution_binding"]["revision"] is None
    with pytest.raises(DomainError) as denied:
        await gateway.run("connections.list", arguments, "legacy-page", case.claim, narrowed)
    assert denied.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    async with case.database.sessions() as session:
        saved = await session.scalar(select(AgentToolReceipt.result).where(
            AgentToolReceipt.run_id == case.claim.internal_id,
            AgentToolReceipt.tool_call_id == "legacy-page"))
        assert saved == original


@pytest.mark.parametrize("connection_case", [None, 120], indirect=True)
async def test_network_probe_releases_parent_transaction_and_same_call_is_not_resent(
    connection_case,
):
    case = connection_case
    case.release.clear()
    arguments = {"connection_id": case.http_id, "revision": 1}
    running = asyncio.create_task(case.call("connections.test", arguments, "probe"))
    await asyncio.wait_for(case.entered.wait(), 2)
    # 如果测试仍持有父Run行锁，此读取会超时。
    metadata = await asyncio.wait_for(
        case.call("connections.get", {"connection_id": case.http_id}, "parallel"), 1
    )
    assert metadata["id"] == case.http_id
    with pytest.raises(DomainError) as pending:
        await case.call("connections.test", arguments, "probe")
    assert pending.value.code == "CONNECTION_TEST_PENDING"
    case.release.set()
    result = await running
    assert result["status"] == "PASSED" and result["connection_revision"] == 1
    assert len(case.requests) == 1
    assert await case.call("connections.test", arguments, "probe") == result
    assert len(case.requests) == 1
    with pytest.raises(DomainError) as changed_input:
        await case.call("connections.test", {"connection_id": case.sql_id, "revision": 1}, "probe")
    assert changed_input.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    assert len(case.requests) == 1
    async with case.database.sessions() as session:
        await ConnectionService(session, case.settings).set_enabled(case.http_id, False, case.actor)
    with pytest.raises(DomainError) as disabled:
        await case.call("connections.test", arguments, "probe")
    assert disabled.value.code == "CONNECTION_DISABLED"


async def test_revocation_during_network_does_not_save_passed(connection_case):
    case = connection_case
    case.release.clear()
    running = asyncio.create_task(
        case.call("connections.test", {"connection_id": case.http_id, "revision": 1}, "revoke")
    )
    await asyncio.wait_for(case.entered.wait(), 2)
    async with case.database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == case.actor.internal_id)
            .values(enabled=False)
        )
    case.release.set()
    with pytest.raises(DomainError) as revoked:
        await running
    assert revoked.value.code == "IDENTITY_REVOKED"
    async with case.database.sessions() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == case.claim.internal_id,
                AgentToolReceipt.tool_call_id == "revoke",
            )
        )
        assert receipt.result == {"receipt_status": "PENDING"}


async def test_inspection_rechecks_generation_and_cannot_leak_prepared_secret(connection_case):
    case = connection_case
    async with case.database.sessions() as session:
        service = ConnectionInspectionService(session, case.settings)
        prepared = await service.prepare(
            ConnectionInspectionQuery(connection_id=case.http_id, revision=1), case.actor
        )
        assert "private-synthetic" not in repr(prepared)
        await session.rollback()
        result = await service.probe(prepared)
        assert result.status == "PASSED"
        await ConnectionService(session, case.settings).rotate(
            case.http_id,
            RotateCredentialCommand(
                expected_generation=1,
                credential=CredentialInput(headers={"Authorization": "Bearer private-new"}),
            ),
            case.actor,
        )
        with pytest.raises(DomainError) as changed:
            await service.verify(prepared, case.actor)
        assert changed.value.code == "CONNECTION_TEST_CHANGED"


async def test_expired_active_budget_prevents_source_probe_and_reservation(connection_case):
    case = connection_case
    async with case.database.sessions.begin() as session:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.run_id == case.claim.internal_id)
            .values(
                budget_deadline=utcnow() - timedelta(seconds=1),
            )
        )
    with pytest.raises(DomainError) as expired:
        await case.call(
            "connections.test", {"connection_id": case.http_id, "revision": 1}, "expired"
        )
    assert expired.value.code == "AGENT_TIME_BUDGET"
    assert not case.requests
    async with case.database.sessions() as session:
        assert (
            await session.scalar(
                select(AgentToolReceipt.id).where(
                    AgentToolReceipt.run_id == case.claim.internal_id,
                    AgentToolReceipt.tool_call_id == "expired",
                )
            )
            is None
        )


async def test_http_probe_uses_shared_service_and_preserves_public_response(connection_case):
    case = connection_case
    app = FastAPI()
    app.include_router(router)
    selected = [case.actor]

    @app.exception_handler(DomainError)
    async def failure(request: Request, error: DomainError):
        return JSONResponse(status_code=error.status_code, content={"error": {"code": error.code}})

    async def session_dependency():
        async with case.database.sessions() as session:
            yield session

    app.dependency_overrides[get_actor] = lambda: selected[0]
    app.dependency_overrides[get_session] = session_dependency
    app.dependency_overrides[get_settings] = lambda: case.settings
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(f"/admin/riskcenter/connections/{case.http_id}/test")
        assert response.status_code == 200
        assert set(response.json()) == {"status", "elapsed_ms"}
        assert response.json()["status"] == "PASSED"
        assert "private-synthetic" not in response.text
        assert len(case.requests) == 1
        selected[0] = await persisted_actor(
            case.database,
            ActorFixtureOptions(
                tenant_id=case.actor.tenant_id,
                username="connection-reader",
                kind="service",
                permissions=frozenset({Permission.READ}),
            ),
        )
        denied = await client.post(f"/admin/riskcenter/connections/{case.http_id}/test")
        assert denied.status_code == 403 and len(case.requests) == 1


async def execution_row(case, *, run_id=None, connection_id=None, revision=1):
    async with case.database.sessions() as session:
        connection_key = await session.scalar(
            select(Connection.id).where(Connection.uid == (connection_id or case.sql_id))
        )
    assert connection_key is not None
    return DatabaseExecutionReceipt(
        tenant_id=case.actor.tenant_id,
        actor_id=case.actor.internal_id,
        run_id=run_id or case.claim.internal_id,
        tool_call_id=new_id(),
        input_digest="a" * 64,
        effect_digest=new_id().ljust(64, "0"),
        attempt=case.claim.attempt,
        attempt_token=case.claim.context.attempt_token,
        connection_id=connection_key,
        connection_revision=revision,
        status=ExecutionReceiptStatus.OUTCOME_UNKNOWN,
        result=None,
        error_code="DATABASE_OUTCOME_UNKNOWN",
    )


async def test_receipts_keep_unknown_and_are_current_run_binding_and_owner_scoped(connection_case):
    case = connection_case
    other = await accepted_agent_run(
        (case.database, case.settings, case.actor), case.config, scenario="other-receipt"
    )
    allowed = await execution_row(case)
    hidden = [
        await execution_row(case, run_id=other.id),
        await execution_row(case, connection_id=case.outside_id),
        await execution_row(case, revision=2),
    ]
    foreign_actor = await execution_row(case)
    foreign_actor.actor_id = (
        await persisted_actor(
            case.database,
            ActorFixtureOptions(tenant_id=case.actor.tenant_id, username="another-owner"),
        )
    ).internal_id
    hidden.append(foreign_actor)
    async with case.database.sessions.begin() as session:
        session.add_all([allowed, *hidden])
    async with case.database.sessions() as session:
        await ConnectionService(session, case.settings).set_enabled(case.sql_id, False, case.actor)
    page = await case.receipt("database.receipts.list", {"limit": 1}, "list")
    assert page["total"] == 1 and page["items"][0]["execution_id"] == allowed.uid
    assert page["items"][0]["status"] == "OUTCOME_UNKNOWN"
    assert page["items"][0]["completion_state"] == "unknown"
    detail = await case.receipt("database.receipts.get", {"execution_id": allowed.uid}, "detail")
    assert detail["completion_state"] == "unknown" and detail["result"] is None
    assert not case.requests
    narrowed = case.config.model_copy(deep=True)
    narrowed.tools.database_connections = []
    with pytest.raises(DomainError):
        await AgentDatabaseReceiptGateway(case.database, case.settings).run(
            "database.receipts.list", {"limit": 1}, "list", case.claim, narrowed
        )
    for row in hidden:
        with pytest.raises(DomainError) as denied:
            await case.receipt("database.receipts.get", {"execution_id": row.uid}, new_id())
        assert denied.value.code == "DATABASE_EXECUTION_NOT_FOUND"
    stale = replace(case.claim, context=replace(case.claim.context, attempt_token="old-token"))
    with pytest.raises(DomainError) as stale_error:
        await AgentDatabaseReceiptGateway(case.database, case.settings).run(
            "database.receipts.get", {"execution_id": allowed.uid}, "detail", stale, case.config
        )
    assert stale_error.value.code == "STALE_ATTEMPT"
    async with case.database.sessions.begin() as session:
        await session.execute(
            update(Identity).where(Identity.id == case.actor.internal_id).values(enabled=False)
        )
    with pytest.raises(DomainError) as revoked:
        await case.receipt("database.receipts.get", {"execution_id": allowed.uid}, "detail")
    assert revoked.value.code == "IDENTITY_REVOKED"
