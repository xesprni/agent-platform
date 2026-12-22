"""账号执行结果、提交顺序与未知事实，避免旧只读 SQL 门禁重新混入。"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from agent_platform.adapters.connectors.execution import (
    SqlAccountExecutor,
    SqlExecutionFailure,
    SqlExecutionRequest,
)
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    ExecutionResultKind,
    RowcountSemantics,
)
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError


def cursor_handle(*, rows=(), columns=(), rowcount=-1):
    """模拟原生 SSCursor；首集 EOF 与 nextset 的结果分别可观察。"""
    from types import SimpleNamespace

    import asyncmy
    from asyncmy.cursors import SSCursor
    from sqlalchemy.dialects.mysql.asyncmy import dialect
    from sqlalchemy.ext.asyncio import AsyncConnection

    cursor = MagicMock(spec=SSCursor)
    cursor.description = (
        tuple((name, None, None, None, None, None, None) for name in columns) if columns else None
    )
    cursor.rowcount = rowcount
    cursor.execute = AsyncMock()
    cursor.fetchone = AsyncMock(
        side_effect=[tuple(row[name] for name in columns) for row in rows] + [None]
    )
    cursor.nextset = AsyncMock(return_value=None)
    cursor.close = AsyncMock()
    driver = MagicMock(spec=asyncmy.Connection)
    driver.cursor.return_value = cursor
    driver.commit = AsyncMock()
    handle = MagicMock(spec=AsyncConnection)
    handle.dialect = dialect()
    handle.get_raw_connection = AsyncMock(return_value=SimpleNamespace(driver_connection=driver))
    return handle, cursor, driver


async def run_command(handle, request, kind):
    """通过与生产相同的驱动准备和发送流程运行游标替身。"""
    command = await SqlAccountExecutor._prepare(handle, request)
    return await SqlAccountExecutor._run(command, request, kind)


async def test_empty_rows_and_unknown_count_are_distinct_from_command():
    handle, cursor, driver = cursor_handle(columns=("n",))
    result = await run_command(handle, SqlExecutionRequest(sql="SHOW SOMETHING"), "sql")
    assert result.result_kind == ExecutionResultKind.ROWS and result.rows == ()
    assert result.affected_rows is None and result.rowcount_semantics == RowcountSemantics.UNKNOWN
    driver.commit.assert_not_called()
    cursor.nextset.assert_awaited_once()
    cursor.close.assert_not_called()
    handle, cursor, _ = cursor_handle(rowcount=-1)
    result = await run_command(
        handle, SqlExecutionRequest(sql="CREATE NEW DIALECT OBJECT"), "sql"
    )
    assert result.result_kind == ExecutionResultKind.COMMAND and result.affected_rows is None
    assert "LIMIT" not in cursor.execute.call_args.args[0]


async def test_driver_count_matches_mysql_update_and_doris_ddl_only_accepted():
    handle, _, driver = cursor_handle(rowcount=7)
    result = await run_command(
        handle, SqlExecutionRequest(sql="UPDATE sample SET n=1"), "sql"
    )
    assert result.affected_rows == 7 and result.rowcount_semantics == RowcountSemantics.MATCHED
    driver.commit.assert_awaited_once()
    handle, _, driver = cursor_handle(rowcount=0)
    result = await run_command(
        handle, SqlExecutionRequest(sql="/* dialect */ ALTER TABLE sample ADD x INT"), "doris"
    )
    assert result.completion_state == CompletionState.ACCEPTED
    driver.commit.assert_not_called()


async def test_result_budget_does_not_rewrite_command_or_claim_write_limit():
    handle, cursor, driver = cursor_handle(columns=("n",), rows=({"n": 1}, {"n": 2}, {"n": 3}))
    result = await run_command(
        handle, SqlExecutionRequest(sql="SELECT n FROM sample", max_rows=1), "sql"
    )
    assert result.rows == ({"n": 1},) and result.truncated
    assert result.completion_state == CompletionState.ACCEPTED
    assert cursor.execute.call_args.args == ("SELECT n FROM sample", ())
    cursor.fetchall.assert_not_called()
    cursor.close.assert_not_called()
    cursor.nextset.assert_not_called()
    driver.commit.assert_not_called()


async def test_commit_confirmation_failure_is_unknown_even_for_server_error():
    import asyncmy

    handle, _, driver = cursor_handle(rowcount=1)
    driver.commit.side_effect = asyncmy.errors.OperationalError(2013, "private")
    with pytest.raises(SqlExecutionFailure) as error:
        await run_command(
            handle, SqlExecutionRequest(sql="INSERT INTO sample VALUES(1)"), "sql"
        )
    assert error.value.unknown and error.value.code == "DATABASE_OUTCOME_UNKNOWN"
    assert error.value.source_code == 2013 and "private" not in str(error.value)


async def test_nextset_error_is_unknown_and_does_not_log_or_drain(caplog):
    import asyncmy

    handle, cursor, driver = cursor_handle(columns=("n",), rows=({"n": 1},))
    cursor.nextset.side_effect = asyncmy.errors.OperationalError(
        1644, "deliberate private source error"
    )
    with pytest.raises(SqlExecutionFailure) as error:
        await run_command(
            handle, SqlExecutionRequest(sql="CALL procedure_with_later_error()"), "sql"
        )
    assert error.value.unknown and error.value.source_code == 1644
    assert "deliberate private" not in str(error.value) and "deliberate private" not in caplog.text
    cursor.close.assert_not_called()
    driver.commit.assert_not_called()


async def test_extra_result_is_accepted_without_consuming_or_closing_it():
    handle, cursor, driver = cursor_handle(columns=("n",), rows=({"n": 1},))
    cursor.nextset.return_value = True
    result = await run_command(
        handle, SqlExecutionRequest(sql="CALL multi_result()"), "sql"
    )
    assert result.rows == ({"n": 1},) and result.truncated
    assert result.completion_state == CompletionState.ACCEPTED
    assert cursor.fetchone.await_count == 2
    cursor.close.assert_not_called()
    driver.commit.assert_not_called()


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE PROCEDURE p() BEGIN SELECT 1; SELECT 2; END",
        "SHOW TABLES",
        "SELECT unknown_future_function()",
        "CREATE FUTURE DIALECT OBJECT",
        "USE another_database",
        "SET @x=1",
    ],
)
def test_account_mode_does_not_reject_unknown_ast_or_session_sql(sql):
    SqlAccountExecutor.validate(SqlExecutionRequest(sql=sql))


@pytest.mark.parametrize(
    "sql", ["BEGIN", "/* x */ START TRANSACTION", "ROLLBACK", "COMMIT", "SAVEPOINT s"]
)
def test_cross_call_transactions_are_explicitly_unsupported(sql):
    with pytest.raises(DomainError) as error:
        SqlAccountExecutor.validate(SqlExecutionRequest(sql=sql))
    assert error.value.code == "DATABASE_TRANSACTION_UNSUPPORTED"


def test_parameter_binding_and_optional_default_namespace():
    with pytest.raises(DomainError) as error:
        SqlAccountExecutor.validate(
            SqlExecutionRequest(sql="SELECT :expected", parameters={"wrong": 1})
        )
    assert error.value.code == "SQL_PARAMETER_MISMATCH"
    source = ConnectionSnapshot(
        id="first-database",
        revision=1,
        kind="sql",
        config=ConnectionConfig(host="localhost", database=None),
    )
    assert source.config.database is None
    literal_sql = "SELECT ':literal' AS value, :id AS id /* :documentation */"
    SqlAccountExecutor.validate(SqlExecutionRequest(sql=literal_sql, parameters={"id": 1}))
    assert str(SqlAccountExecutor.statement(literal_sql).compile()) == literal_sql


@pytest.mark.parametrize(
    "message,denied",
    [
        ("errCode = 2, detailMessage = Access denied; privilege required", True),
        ("errCode = 2, detailMessage = LOAD command denied to user 'reader'", True),
        ("errCode = 2, detailMessage = MEM_ALLOC_FAILED", False),
    ],
)
def test_doris_generic_code_only_maps_confirmed_permission_prefix(message, denied):
    assert SqlAccountExecutor._permission_denied("doris", 1105, message) is denied
    assert not SqlAccountExecutor._permission_denied("sql", 1105, message)


@pytest.mark.parametrize("max_rows", [1000, 20000])
async def test_service_does_not_redeliver_after_saved_unknown(max_rows):
    from agent_platform.adapters.connectors.base import ConnectorRegistry
    from agent_platform.adapters.connectors.sql import SQLConnector
    from agent_platform.modules.connections.execution import SqlExecutionService
    from agent_platform.modules.connections.execution_receipts import ExecutionReservation
    from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand

    connector = MagicMock(spec=SQLConnector)
    connector.execute = AsyncMock()
    access = MagicMock()
    access.connection.kind = "sql"
    access.connection.revision = 1
    access.connection.model_dump.return_value = {"id": "test", "revision": 1}
    access.binding.max_rows, access.binding.timeout_ms = max_rows, 30000
    access.binding.model_dump.return_value = {}
    authorizer = MagicMock(authorize=AsyncMock(return_value=access))
    service = SqlExecutionService(MagicMock(), authorizer, ConnectorRegistry({"sql": connector}))
    service.receipts.reserve = AsyncMock(
        return_value=ExecutionReservation(execution_id="old", send=False)
    )
    with pytest.raises(DomainError) as error:
        await service.execute(
            SqlExecutionCommand(connection_id="test", sql="INSERT INTO t VALUES(1)", max_rows=max_rows), MagicMock()
        )
    assert error.value.code == "DATABASE_OUTCOME_UNKNOWN"
    connector.execute.assert_not_called()


@pytest.mark.parametrize("row_count", [1001, 20001])
async def test_large_account_row_budget_reaches_driver_and_receipt(row_count):
    """从绑定/命令经过服务到流式游标和回执，不能在任何一层重新裁成1000行。"""
    from types import SimpleNamespace

    from agent_platform.adapters.connectors.base import ConnectorRegistry
    from agent_platform.adapters.connectors.sql import SQLConnector
    from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
    from agent_platform.modules.connections.execution import SqlExecutionService
    from agent_platform.modules.connections.execution_receipts import ExecutionReservation
    from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand

    source = ConnectionSnapshot(
        id="test", revision=1, kind="sql", config=ConnectionConfig(host="localhost")
    )
    binding = DatabaseExecutionBinding(
        binding_protocol_version=1, access_mode="database_account",
        connection_id="test", revision=1, max_rows=row_count,
    )
    access = SimpleNamespace(connection=source, binding=binding)
    handle, cursor, _ = cursor_handle(
        columns=("n",), rows=({"n": index} for index in range(row_count))
    )

    async def execute(connection, request, context):
        SqlAccountExecutor.validate(request)
        return await run_command(handle, request, connection.kind)

    connector = MagicMock(spec=SQLConnector)
    connector.execute = AsyncMock(side_effect=execute)
    service = SqlExecutionService(
        MagicMock(), MagicMock(authorize=AsyncMock(return_value=access)),
        ConnectorRegistry({"sql": connector}),
    )
    service.receipts.reserve = AsyncMock(
        return_value=ExecutionReservation(execution_id="large-result", send=True)
    )
    service.receipts.observe = AsyncMock()
    service.receipts.assert_active = AsyncMock()
    result = await service.execute(
        SqlExecutionCommand(connection_id="test", sql="SELECT n FROM sample", max_rows=row_count + 1000),
        MagicMock(),
    )
    assert result.returned_rows == row_count and not result.truncated
    assert connector.execute.call_args.args[1].max_rows == row_count
    assert result.rows[-1] == {"n": row_count - 1}
    assert service.receipts.observe.call_args.args[0].rows == result.rows
    assert cursor.execute.call_args.args == ("SELECT n FROM sample", ())
    cursor.fetchall.assert_not_called()
    cursor.close.assert_not_called()


async def test_large_row_budget_still_stops_at_bytes_without_consuming_tail():
    handle, cursor, driver = cursor_handle(
        columns=("n",), rows=({"n": "x" * 100} for _ in range(10))
    )
    request = SqlExecutionRequest(sql="SELECT n FROM sample", max_rows=20000, max_bytes=200)
    SqlAccountExecutor.validate(request)
    result = await run_command(handle, request, "sql")
    assert len(result.rows) == 1 and result.truncated
    assert result.completion_state == CompletionState.ACCEPTED
    assert cursor.fetchone.await_count == 2
    cursor.fetchall.assert_not_called()
    cursor.nextset.assert_not_called()
    cursor.close.assert_not_called()
    driver.commit.assert_not_called()


@pytest.mark.parametrize("row_count", [0, -1, 1.5, True, "20000", 9007199254740992])
def test_account_row_budget_requires_positive_exact_json_integer(row_count):
    from pydantic import ValidationError

    from agent_platform.modules.connections.doris_schemas import DatabaseExecutionBinding
    from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand

    with pytest.raises(ValidationError):
        SqlExecutionCommand(connection_id="test", sql="SELECT 1", max_rows=row_count)
    with pytest.raises(ValidationError):
        DatabaseExecutionBinding(
            binding_protocol_version=1, access_mode="database_account",
            connection_id="test", revision=1, max_rows=row_count,
        )
    with pytest.raises(DomainError) as error:
        SqlAccountExecutor.validate(SqlExecutionRequest(sql="SELECT 1", max_rows=row_count))
    assert error.value.code == "DATABASE_INVALID_ARGUMENT"


def test_account_default_rows_and_legacy_query_limits_are_preserved():
    from pydantic import ValidationError

    from agent_platform.modules.connections.doris_schemas import (
        DatabaseExecutionBinding,
        DorisQueryCommand,
    )
    from agent_platform.modules.connections.execution_schemas import SqlExecutionCommand

    command = SqlExecutionCommand(connection_id="test", sql="SELECT 1")
    binding = DatabaseExecutionBinding(
        binding_protocol_version=1, access_mode="database_account", connection_id="test", revision=1,
    )
    assert command.model_dump() == {
        "connection_id": "test", "sql": "SELECT 1", "parameters": {},
        "max_rows": 1000, "timeout_ms": 30000,
    }
    assert binding.max_rows == SqlExecutionRequest(sql="SELECT 1").max_rows == 1000
    with pytest.raises(ValidationError):
        DorisQueryCommand(connection_id="test", database="test", sql="SELECT 1", max_rows=1001)


@pytest.mark.parametrize(
    "failure", ["pool_timeout", "cancel_before_send", "cancel_after_send", "driver_setup"]
)
async def test_receipt_distinguishes_dispatch_boundary(failure: str) -> None:
    """贯穿服务、SQL 连接器和真实池，按驱动是否已经看到命令区分超时/取消回执。"""
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import AsyncEngine

    from agent_platform.adapters.connectors.base import ConnectorRegistry
    from agent_platform.adapters.connectors.sql import SQLConnector
    from agent_platform.adapters.pools.registry import Credential, PoolRegistry, PoolResource
    from agent_platform.modules.connections.doris_schemas import (
        DatabaseAccountAccess,
        DatabaseExecutionBinding,
        DatabaseToolContext,
    )
    from agent_platform.modules.connections.execution import SqlExecutionService
    from agent_platform.modules.connections.execution_receipts import ExecutionReservation
    from agent_platform.modules.connections.execution_schemas import (
        ExecutionReceiptStatus,
        SqlExecutionCommand,
    )
    from agent_platform.shared.contracts import ExecutionContext

    source = ConnectionSnapshot(
        id="test",
        revision=1,
        kind="sql",
        config=ConnectionConfig(
            host="unused.test",
            pool_size=1,
            max_overflow=0,
            pool_timeout_seconds=0.02,
        ),
    )
    binding = DatabaseExecutionBinding(
        binding_protocol_version=1,
        access_mode="database_account",
        connection_id="test",
        revision=1,
    )
    execution = ExecutionContext(
        tenant_id="a",
        actor_id="actor",
        run_id="run",
        as_of_time=datetime.now(UTC),
        attempt_token="test-attempt",
        workload="agent.analysis",
        deadline=None,
    )
    ctx = DatabaseToolContext(execution=execution, tool_call_id="call", bindings=(binding,))
    auth = MagicMock(
        authorize=AsyncMock(return_value=DatabaseAccountAccess(connection=source, binding=binding))
    )
    handle, cursor, _ = cursor_handle(columns=("n",))
    engine = MagicMock(spec=AsyncEngine)
    engine.connect.return_value.__aenter__ = AsyncMock(return_value=handle)
    resolver = MagicMock(resolve=AsyncMock(return_value=Credential(generation="1")))
    factory = MagicMock(create=AsyncMock(return_value=PoolResource(engine=engine)))
    pools = PoolRegistry(resolver, factory=factory)
    service = SqlExecutionService(
        MagicMock(), auth, ConnectorRegistry({"sql": SQLConnector(pools)})
    )
    service.receipts.reserve = AsyncMock(
        return_value=ExecutionReservation(execution_id="receipt", send=True)
    )
    service.receipts.observe = AsyncMock()
    call = SqlExecutionCommand(connection_id="test", sql="SELECT 1 AS n")
    try:
        if failure == "pool_timeout":
            async with pools.lease(source, execution):
                with pytest.raises(DomainError) as rejected:
                    await service.execute(call, ctx)
            assert (rejected.value.code, rejected.value.status_code) == ("POOL_TIMEOUT", 503)
            engine.connect.assert_not_called()
            expected = "POOL_TIMEOUT"
        elif failure == "driver_setup":
            handle.get_raw_connection.return_value.driver_connection = object()
            with pytest.raises(DomainError) as rejected:
                await service.execute(call, ctx)
            assert rejected.value.code == "CONNECTOR_KIND_MISMATCH"
            expected = "CONNECTOR_KIND_MISMATCH"
        else:
            reached = asyncio.Event()

            async def pause(*args, **kwargs):
                reached.set()
                await asyncio.Event().wait()

            stage = handle.get_raw_connection if failure == "cancel_before_send" else cursor.execute
            stage.side_effect = pause
            task = asyncio.create_task(service.execute(call, ctx))
            await asyncio.wait_for(reached.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            expected = (
                "DATABASE_CANCELLED_BEFORE_DISPATCH"
                if failure == "cancel_before_send"
                else "DATABASE_OUTCOME_UNKNOWN"
            )
        result, status, _ = service.receipts.observe.await_args.args
        assert result.error_code == expected
        if failure == "cancel_after_send":
            assert (
                status == ExecutionReceiptStatus.OUTCOME_UNKNOWN
                and result.completion_state == CompletionState.UNKNOWN
            )
            cursor.execute.assert_awaited_once()
        else:
            assert (
                status == ExecutionReceiptStatus.REJECTED
                and result.completion_state == CompletionState.COMPLETED
            )
            cursor.execute.assert_not_awaited()
    finally:
        await pools.close()


@pytest.mark.parametrize(
    ("stage", "sql", "code", "expected_code"),
    [
        ("first_response", "INSERT INTO t VALUES(1)", 1062, "DATABASE_SOURCE_REJECTED"),
        ("first_response", "INSERT INTO t VALUES(1)", 1142, "DATABASE_SOURCE_PERMISSION_DENIED"),
        ("first_response", "/* run */ CALL partial_write()", 1062, "DATABASE_OUTCOME_UNKNOWN"),
        ("invalidate", "INSERT INTO t VALUES(1)", 1142, "DATABASE_OUTCOME_UNKNOWN"),
        ("exit", "INSERT INTO t VALUES(1)", 1062, "DATABASE_OUTCOME_UNKNOWN"),
    ],
)
async def test_source_rejection_requires_a_definitive_first_response(
    stage, sql, code, expected_code
):
    """同一错误码在首个命令应答、过程内部与成功后的连接清理阶段含义不同。"""
    from datetime import UTC, datetime

    import asyncmy
    from sqlalchemy.ext.asyncio import AsyncEngine

    from agent_platform.adapters.pools.registry import PoolRegistry, PoolResource
    from agent_platform.shared.contracts import ExecutionContext

    pools = MagicMock(spec=PoolRegistry)
    engine = MagicMock(spec=AsyncEngine)
    pools.lease.return_value.__aenter__.return_value = PoolResource(engine=engine)
    session = engine.connect.return_value
    handle, cursor, driver = cursor_handle(rowcount=1)
    session.__aenter__.return_value = handle
    stages = {
        "first_response": cursor.execute,
        "invalidate": handle.invalidate,
        "exit": session.__aexit__,
    }
    stages[stage].side_effect = asyncmy.errors.OperationalError(code, "private")
    source = ConnectionSnapshot(
        id="test", revision=1, kind="sql", config=ConnectionConfig(host="unused")
    )
    ctx = ExecutionContext(
        tenant_id="a",
        actor_id="actor",
        run_id="run",
        attempt_token="attempt",
        as_of_time=datetime.now(UTC),
        deadline=None,
    )
    with pytest.raises(SqlExecutionFailure) as failure:
        await SqlAccountExecutor(pools).execute(source, SqlExecutionRequest(sql=sql), ctx)
    assert failure.value.code == expected_code and failure.value.source_code == code
    assert failure.value.unknown == (expected_code == "DATABASE_OUTCOME_UNKNOWN")
    assert "private" not in failure.value.message
    if stage != "first_response":
        driver.commit.assert_awaited_once()
