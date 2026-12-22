"""真实 MySQL ORM 回执与独立源：并发、提交确认丢失、持久失败和终态观察。"""

import asyncio
from contextlib import suppress
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from database_execution_fixtures import account_source as account_source
from database_execution_fixtures import execution_database as execution_database
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select
from test_core import bundle as current_policy_fixture

from agent_platform.adapters.connectors.execution import SqlExecutionRequest
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.connections.doris_authorization import DatabaseAccountAuthorizer
from agent_platform.modules.connections.doris_schemas import (
    DatabaseExecutionBinding,
    DatabaseToolContext,
)
from agent_platform.modules.connections.execution import SqlExecutionService
from agent_platform.modules.connections.execution_models import (
    DatabaseExecutionReceipt,
    ExecutionReceiptStatus,
)
from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def make_service(platform, source_fixture, *, port=None):
    """正式服务接受独立SIMULATION用例，平台身份/连接/run均不手写 SQL。"""
    database, settings = platform
    source, credentials, _ = source_fixture
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=f"execute-{new_id()}", username="execution-test")
    )
    async with database.sessions() as session:
        saved = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name="隔离执行源",
                kind=source.kind,
                config=source.config.model_copy(update={"port": port}) if port else source.config,
                credential=CredentialInput(
                    username=credentials.username, password=credentials.password
                ),
            ),
            actor,
        )
    runs = RunService(database, settings)
    async with database.sessions.begin() as session:
        run = await runs.accept_generic(
            session,
            GenericRunCommand(
                business_id="validation-business",
                kind="SIMULATION",
                mode="ANALYSIS",
                request_id=new_id(),
                scenario="external-account-test",
                payload={},
                snapshot=current_policy_fixture(),
            ),
            actor,
        )
    claim = await runs.claim(run.uid, kind="SIMULATION")
    assert claim is not None
    context = DatabaseToolContext(
        execution=replace(claim.context, workload="agent.analysis"),
        tool_call_id="create",
        bindings=(
            DatabaseExecutionBinding(
                binding_protocol_version=1,
                access_mode="database_account",
                connection_id=saved["id"],
                revision=1,
            ),
        ),
    )
    runtime = Runtime(database, settings)
    service = SqlExecutionService(
        database, DatabaseAccountAuthorizer(database, settings), runtime.connectors
    )
    return service, context, runtime, actor


async def command(service, context, sql, call_id, **options):
    return await service.execute(
        SqlExecutionCommand(connection_id=context.bindings[0].connection_id, sql=sql, **options),
        replace(context, tool_call_id=call_id),
    )


async def row_count(runtime, source, context):
    from agent_platform.adapters.connectors.sql import SQLConnector
    from agent_platform.adapters.pools.registry import PoolRegistry

    pools = PoolRegistry(source[1])
    try:
        value = await SQLConnector(pools).execute(
            source[0],
            SqlExecutionRequest(sql="SELECT COUNT(*) AS n FROM events"),
            context.execution,
        )
        return value.rows[0]["n"]
    finally:
        await pools.close()


async def test_real_receipt_same_call_concurrency_cached_result_and_conflict(
    execution_database, account_source
):
    service, context, runtime, _ = await make_service(execution_database, account_source)
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")
        results = await asyncio.gather(
            command(service, context, "INSERT INTO events VALUES(1)", "insert"),
            command(service, context, "INSERT INTO events VALUES(1)", "insert"),
            return_exceptions=True,
        )
        assert any(not isinstance(result, Exception) for result in results)
        assert all(
            not isinstance(result, Exception)
            or isinstance(result, DomainError)
            and result.code == "DATABASE_OUTCOME_UNKNOWN"
            for result in results
        )
        cached = await command(service, context, "INSERT INTO events VALUES(1)", "insert")
        assert cached.affected_rows == 1
        assert await row_count(runtime, account_source, context) == 1
        with pytest.raises(DomainError) as conflict:
            await command(service, context, "INSERT INTO events VALUES(2)", "insert")
        assert conflict.value.code == "TOOL_CALL_CONFLICT"
        await command(service, context, "INSERT INTO events VALUES(1)", "new-explicit-call")
        assert await row_count(runtime, account_source, context) == 2
        database, _ = execution_database
        async with database.sessions() as session:
            receipts = (
                await session.scalars(
                    select(DatabaseExecutionReceipt).where(
                        DatabaseExecutionReceipt.run_id.in_(
                            select(Run.id).where(Run.uid == context.execution.run_id)
                        )
                    )
                )
            ).all()
        assert len(receipts) == 3 and all(
            row.status == ExecutionReceiptStatus.COMPLETED for row in receipts
        )
    finally:
        await runtime.close()


async def test_pool_timeout_is_rejected_and_new_call_can_send(execution_database, account_source):
    """池占满时落确定拒绝回执；相同调用复用事实，新调用可以在归还后发送。"""
    source, writer, reader = account_source
    config = source.config.model_copy(update={"pool_timeout_seconds": 0.05})
    service, context, runtime, _ = await make_service(
        execution_database, (source.model_copy(update={"config": config}), writer, reader)
    )
    sql = "SELECT 1 AS n"
    try:
        connection_id = context.bindings[0].connection_id
        access = await service.authorizer.authorize(connection_id, context)
        async with runtime.pools.lease(access.connection, context.execution):
            with pytest.raises(DomainError) as rejected:
                await command(service, context, sql, "pool-full")
            assert rejected.value.code == "POOL_TIMEOUT"
        with pytest.raises(DomainError) as replayed:
            await command(service, context, sql, "pool-full")
        assert replayed.value.code == "POOL_TIMEOUT"
        result = await command(service, context, sql, "after-release")
        assert result.rows == [{"n": 1}]
        database, _ = execution_database
        async with database.sessions() as session:
            receipts = await session.execute(
                select(DatabaseExecutionReceipt.tool_call_id, DatabaseExecutionReceipt.status)
                .join(Run, DatabaseExecutionReceipt.run_id == Run.id)
                .where(Run.uid == context.execution.run_id)
            )
            assert dict(receipts.all()) == {
                "pool-full": ExecutionReceiptStatus.REJECTED,
                "after-release": ExecutionReceiptStatus.COMPLETED,
            }
    finally:
        await runtime.close()


async def test_real_receipt_save_failure_blocks_old_and_new_call_without_resend(
    execution_database, account_source, monkeypatch
):
    service, context, runtime, _ = await make_service(execution_database, account_source)
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")
        monkeypatch.setattr(
            service.receipts,
            "observe",
            AsyncMock(side_effect=RuntimeError("injected receipt commit failure")),
        )
        for call_id, options in (
            ("insert", {}),
            ("insert", {}),
            ("changed-call", {"max_rows": 2, "timeout_ms": 5000}),
        ):
            with pytest.raises(DomainError) as unknown:
                await command(service, context, "INSERT INTO events VALUES(1)", call_id, **options)
            assert unknown.value.code == "DATABASE_OUTCOME_UNKNOWN"
        assert await row_count(runtime, account_source, context) == 1
        database, _ = execution_database
        async with database.sessions() as session:
            pending = await session.scalar(
                select(DatabaseExecutionReceipt).where(
                    DatabaseExecutionReceipt.run_id.in_(
                        select(Run.id).where(Run.uid == context.execution.run_id)
                    ),
                    DatabaseExecutionReceipt.tool_call_id == "insert",
                )
            )
        assert pending.status == ExecutionReceiptStatus.PENDING
    finally:
        await runtime.close()


async def test_procedure_can_commit_before_its_first_error_response(execution_database, account_source):
    """过程首个应答即重复键码，独立连接仍能看到之前的提交；更换调用 ID 不能重发。"""
    service, context, runtime, _ = await make_service(execution_database, account_source)
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "table")
        await command(
            service, context,
            "CREATE PROCEDURE write_then_error() BEGIN INSERT INTO events VALUES(1); COMMIT; "
            "SIGNAL SQLSTATE '23000' SET MYSQL_ERRNO=1062, MESSAGE_TEXT='fixture'; END",
            "procedure",
        )
        for call_id in ("first", "another-id"):
            with pytest.raises(DomainError) as unknown:
                await command(service, context, "CALL write_then_error()", call_id)
            assert unknown.value.code == "DATABASE_OUTCOME_UNKNOWN"
        assert await row_count(runtime, account_source, context) == 1
    finally:
        await runtime.close()


async def test_real_procedure_later_error_is_unknown_private_and_never_resent(
    execution_database, account_source, caplog
):
    service, context, runtime, _ = await make_service(execution_database, account_source)
    database, _ = execution_database
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")
        await command(
            service,
            context,
            "CREATE PROCEDURE later_failure() BEGIN INSERT INTO events VALUES(1); SELECT 1 AS initial_value; SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='review deliberate source failure'; END",
            "procedure",
        )
        for call_id in ("call", "call", "different-call"):
            with pytest.raises(DomainError) as unknown:
                await command(service, context, "CALL later_failure()", call_id)
            assert unknown.value.code == "DATABASE_OUTCOME_UNKNOWN"
            assert "review deliberate source failure" not in str(unknown.value)
        assert await row_count(runtime, account_source, context) == 1
        async with database.sessions() as session:
            receipt = await session.scalar(
                select(DatabaseExecutionReceipt).where(
                    DatabaseExecutionReceipt.run_id.in_(
                        select(Run.id).where(Run.uid == context.execution.run_id)
                    ),
                    DatabaseExecutionReceipt.tool_call_id == "call",
                )
            )
        assert receipt.status == ExecutionReceiptStatus.OUTCOME_UNKNOWN
        assert receipt.source_error_code == 1644 and receipt.result["source_error_code"] == 1644
        assert "review deliberate source failure" not in caplog.text
        assert "Error closing cursor" not in caplog.text
    finally:
        await runtime.close()


async def test_real_call_budget_does_not_drain_or_resend_on_cached_call(
    execution_database, account_source
):
    service, context, runtime, _ = await make_service(execution_database, account_source)
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")
        await command(
            service,
            context,
            "CREATE PROCEDURE limited_result() BEGIN INSERT INTO events VALUES(1); SELECT REPEAT('x',65536) AS payload UNION ALL SELECT REPEAT('y',65536) UNION ALL SELECT SLEEP(5); SELECT 2 AS later_value; END",
            "procedure",
        )
        import time

        started = time.monotonic()
        first = await command(
            service, context, "CALL limited_result()", "call", max_rows=1, timeout_ms=2000
        )
        assert first.truncated and first.completion_state == "accepted"
        assert time.monotonic() - started < 2
        again = await command(
            service, context, "CALL limited_result()", "call", max_rows=1, timeout_ms=2000
        )
        assert again.execution_id == first.execution_id
        assert await row_count(runtime, account_source, context) == 1
    finally:
        await runtime.close()


async def test_real_late_observation_preserves_cancelled_run(
    execution_database, account_source, monkeypatch
):
    service, context, runtime, actor = await make_service(execution_database, account_source)
    database, settings = execution_database
    connector = runtime.connectors.get("sql")
    original = connector.execute
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")

        async def cancel_after_commit(*args):
            result = await original(*args)
            await RunService(database, settings).cancel(context.execution.run_id, actor)
            return result

        monkeypatch.setattr(connector, "execute", cancel_after_commit)
        with pytest.raises(DomainError) as stale:
            await command(service, context, "INSERT INTO events VALUES(1)", "late")
        assert stale.value.code == "STALE_ATTEMPT"
        async with database.sessions() as session:
            run = await session.scalar(select(Run).where(Run.uid == context.execution.run_id))
            receipt = await session.scalar(
                select(DatabaseExecutionReceipt).where(
                    DatabaseExecutionReceipt.run_id == run.id,
                    DatabaseExecutionReceipt.tool_call_id == "late",
                )
            )
        assert run.status == RunStatus.CANCELLED and run.result is None
        assert (
            receipt.status == ExecutionReceiptStatus.COMPLETED
            and receipt.result["affected_rows"] == 1
        )
    finally:
        await runtime.close()


async def test_real_private_receipt_api_no_data_read_or_external_resend(
    execution_database, account_source, monkeypatch
):
    import httpx
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    from agent_platform.api.connections.database_executions import router
    from agent_platform.api.dependencies import get_actor, get_session
    from agent_platform.modules.connections.execution_receipts import ReserveExecutionCommand

    service, context, runtime, actor = await make_service(execution_database, account_source)
    database, _ = execution_database
    try:
        completed = await command(service, context, "CREATE TABLE events(id INT)", "create")
        # 确定源端对象错误保存 REJECTED，不能伪装成功空结果或未决状态。
        with pytest.raises(DomainError) as rejected:
            await command(service, context, "INSERT INTO absent_object VALUES(1)", "reject")
        assert rejected.value.code == "DATABASE_SOURCE_REJECTED"
        async with database.sessions() as session:
            rejected_receipt = await session.scalar(
                select(DatabaseExecutionReceipt).where(
                    DatabaseExecutionReceipt.run_id.in_(
                        select(Run.id).where(Run.uid == context.execution.run_id)
                    ),
                    DatabaseExecutionReceipt.tool_call_id == "reject",
                )
            )
        assert rejected_receipt.status == ExecutionReceiptStatus.REJECTED
        assert rejected_receipt.result["completion_state"] == "completed"
        pending = await service.receipts.reserve(
            ReserveExecutionCommand(
                fingerprint="pending-input",
                effect_digest="pending-effect",
                connection_id=context.bindings[0].connection_id,
                revision=1,
            ),
            replace(context, tool_call_id="pending"),
        )
        selected = [
            actor.model_copy(
                update={"permissions": frozenset({Permission.READ, Permission.EXECUTE})}
            )
        ]
        app = FastAPI()
        app.include_router(router)

        @app.exception_handler(DomainError)
        async def failure(request: Request, error: DomainError):
            return JSONResponse(
                status_code=error.status_code, content={"error": {"code": error.code}}
            )

        async def session_dependency():
            async with database.sessions() as session:
                yield session

        app.dependency_overrides[get_actor] = lambda: selected[0]
        app.dependency_overrides[get_session] = session_dependency
        monkeypatch.setattr(
            runtime.connectors.get("sql"),
            "execute",
            AsyncMock(side_effect=AssertionError("只读回执不能回源")),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            path = f"/admin/riskcenter/database-executions/{completed.execution_id}"
            response = await client.get(path)
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "COMPLETED" and body["result"]["affected_rows"] == 0
            assert not {
                "actor_id",
                "tenant_id",
                "attempt_token",
                "input_digest",
                "effect_digest",
                "sql",
                "parameters",
            }.intersection(body)
            listed = await client.get(
                "/admin/riskcenter/database-executions", params={"run_id": context.execution.run_id, "limit": 1}
            )
            assert listed.status_code == 200 and listed.json()["total"] == 3
            assert len(listed.json()["items"]) == 1 and "result" not in listed.json()["items"][0]
            pending_detail = await client.get(f"/admin/riskcenter/database-executions/{pending.execution_id}")
            assert pending_detail.json()["status"] == "PENDING"
            assert (
                pending_detail.json()["completion_state"] == "unknown"
                and pending_detail.json()["result"] is None
            )
            missing_page = await client.get("/admin/riskcenter/database-executions", params={"run_id": new_id()})
            assert missing_page.status_code == 404
            missing = await client.get(f"/admin/riskcenter/database-executions/{new_id()}")
            assert missing.status_code == 404
            for other in (
                await persisted_actor(
                    database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="other")
                ),
                actor.model_copy(update={"tenant_id": new_id()}),
            ):
                selected[0] = other
                response = await client.get(path)
                assert response.status_code == 404 and response.json() == missing.json()
                private_page = await client.get(
                    "/admin/riskcenter/database-executions", params={"run_id": context.execution.run_id}
                )
                assert (
                    private_page.status_code == 404 and private_page.json() == missing_page.json()
                )
            for permissions in ({Permission.READ}, {Permission.EXECUTE}):
                selected[0] = actor.model_copy(update={"permissions": frozenset(permissions)})
                assert (await client.get(path)).status_code == 403
                assert (
                    await client.get(
                        "/admin/riskcenter/database-executions", params={"run_id": context.execution.run_id}
                    )
                ).status_code == 403
    finally:
        await runtime.close()


class CommitAckProxy:
    """专属测试 TCP 代理，在源端回复 COMMIT 后丢弃确认，不干扰共享服务。"""

    def __init__(self, host, port):
        self.host, self.port = host, port
        self.armed = False
        self.seen_statement = False
        self.drop = False
        self.fired = asyncio.Event()
        self.block = False
        self.release = asyncio.Event()
        self.handlers = set()

    async def accept(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        upstream_reader, upstream_writer = await asyncio.open_connection(self.host, self.port)

        async def pump(source, target, *, response=False):
            while True:
                header = await source.readexactly(4)
                data = await source.readexactly(int.from_bytes(header[:3], "little"))
                if not response and self.armed and data.startswith(b"\x03"):
                    sql = data[1:].strip().upper()
                    if sql.startswith(b"INSERT INTO EVENTS"):
                        self.seen_statement = True
                    elif self.seen_statement and sql == b"COMMIT":
                        self.drop = True
                if response and self.drop:
                    self.armed = False
                    self.drop = False
                    self.fired.set()
                    if self.block:
                        await self.release.wait()
                    return
                target.write(header + data)
                await target.drain()

        pumps = [
            asyncio.create_task(pump(reader, upstream_writer)),
            asyncio.create_task(pump(upstream_reader, writer, response=True)),
        ]
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for job in pumps:
                job.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            for handle in (writer, upstream_writer):
                handle.close()
                with suppress(ConnectionError):
                    await handle.wait_closed()
            self.handlers.discard(task)

    async def close(self):
        self.release.set()
        for task in tuple(self.handlers):
            task.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)


@pytest.mark.parametrize("fault", ["lost_ack", "timeout", "cancel"])
async def test_real_commit_ok_lost_is_unknown_and_new_call_cannot_resend(
    execution_database, account_source, fault
):
    source = account_source[0]
    proxy = CommitAckProxy(source.config.host, source.config.port)
    server = await asyncio.start_server(proxy.accept, "127.0.0.1", 0)
    service, context, runtime, _ = await make_service(
        execution_database, account_source, port=server.sockets[0].getsockname()[1]
    )
    try:
        await command(service, context, "CREATE TABLE events(id INT)", "create")
        proxy.armed = True
        proxy.block = fault != "lost_ack"
        options = {"timeout_ms": 200} if fault == "timeout" else {}
        executing = asyncio.create_task(
            command(service, context, "INSERT INTO events VALUES(1)", "lost-commit", **options)
        )
        await asyncio.wait_for(proxy.fired.wait(), 5)
        if fault == "cancel":
            executing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await executing
        else:
            with pytest.raises(DomainError) as unknown:
                await executing
            assert unknown.value.code == "DATABASE_OUTCOME_UNKNOWN"
        # 独立直连核验外部副作用，回执恢复和换 ID/预算均不得再次发送该 SQL。
        assert await row_count(runtime, account_source, context) == 1
        for call_id in ("lost-commit", "new-id"):
            with pytest.raises(DomainError) as blocked:
                await command(service, context, "INSERT INTO events VALUES(1)", call_id, **options)
            assert blocked.value.code == "DATABASE_OUTCOME_UNKNOWN"
        assert await row_count(runtime, account_source, context) == 1
        database, _ = execution_database
        async with database.sessions() as session:
            receipt = await session.scalar(
                select(DatabaseExecutionReceipt).where(
                    DatabaseExecutionReceipt.run_id.in_(
                        select(Run.id).where(Run.uid == context.execution.run_id)
                    ),
                    DatabaseExecutionReceipt.tool_call_id == "lost-commit",
                )
            )
        assert receipt.status == ExecutionReceiptStatus.OUTCOME_UNKNOWN
    finally:
        await runtime.close()
        server.close()
        await server.wait_closed()
        await proxy.close()
