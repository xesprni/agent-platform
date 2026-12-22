"""真实隔离 MySQL/Doris：账号权限、提交、结果协议、会话清理与单语句。"""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from database_execution_fixtures import account_source as account_source

from agent_platform.adapters.connectors.execution import SqlExecutionRequest
from agent_platform.adapters.connectors.sql import SQLConnector
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    ExecutionResultKind,
    RowcountSemantics,
)
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


def execution_context():
    return ExecutionContext(
        tenant_id="isolated-execute",
        actor_id="writer",
        run_id="driver-test",
        attempt_token="test",
        workload="agent.analysis",
        deadline=datetime.now(UTC) + timedelta(seconds=90),
        as_of_time=datetime.now(UTC),
    )


@pytest.mark.parametrize("account_source", ["sql", "doris"], indirect=True)
async def test_real_account_dql_dml_ddl_and_reader_rejection(account_source):
    source, writer, reader = account_source
    pools, reader_pools = PoolRegistry(writer), PoolRegistry(reader)
    connector, readonly = SQLConnector(pools), SQLConnector(reader_pools)
    context = execution_context()

    async def execute(sql, parameters=None, **options):
        return await connector.execute(
            source, SqlExecutionRequest(sql=sql, parameters=parameters or {}, **options), context
        )

    try:
        ddl = "CREATE TABLE sample (id BIGINT PRIMARY KEY, note VARCHAR(100))"
        if source.kind == "doris":
            ddl = "CREATE TABLE sample (id BIGINT, note VARCHAR(100)) UNIQUE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES ('replication_num'='1')"
        created = await execute(ddl)
        assert created.result_kind == ExecutionResultKind.COMMAND
        inserted = await execute(
            "INSERT INTO sample VALUES(1,:note),(2,'second')",
            {"note": "value'; DROP TABLE sample; --"},
        )
        assert inserted.completion_state == CompletionState.COMPLETED
        rows = await execute("SELECT * FROM sample ORDER BY id")
        assert len(rows.rows) == 2 and rows.rows[0]["note"].startswith("value'")
        assert rows.credential_generation == "isolated-test-1"
        updated = await execute("UPDATE sample SET note='updated' WHERE id=1")
        assert updated.result_kind == ExecutionResultKind.COMMAND
        if source.kind == "sql":
            assert (
                updated.affected_rows == 1
                and updated.rowcount_semantics == RowcountSemantics.MATCHED
            )
        empty = await execute("SELECT * FROM sample WHERE id=999")
        assert empty.result_kind == ExecutionResultKind.ROWS and empty.rows == ()
        truncated = await execute("SELECT * FROM sample ORDER BY id", max_rows=1)
        assert truncated.truncated and len(truncated.rows) == 1
        assert truncated.completion_state == CompletionState.ACCEPTED
        show = await execute("SHOW TABLES")
        assert show.result_kind == ExecutionResultKind.ROWS and len(show.rows) == 1
        altered = await execute("ALTER TABLE sample ADD COLUMN extra INT DEFAULT '0'")
        assert altered.completion_state == (
            CompletionState.ACCEPTED if source.kind == "doris" else CompletionState.COMPLETED
        )
        if source.kind == "doris":
            for _ in range(60):
                jobs = await execute("SHOW ALTER TABLE COLUMN")
                if jobs.rows and all(str(row.get("State")) == "FINISHED" for row in jobs.rows):
                    break
                await asyncio.sleep(0.2)
            else:
                pytest.fail("独立 Doris ALTER 未在有界核验内完成")
        with pytest.raises(DomainError) as denied:
            await readonly.execute(
                source,
                SqlExecutionRequest(sql="INSERT INTO sample(id,note) VALUES(3,'denied')"),
                context,
            )
        assert denied.value.code == "DATABASE_SOURCE_PERMISSION_DENIED"
        deleted = await execute("DELETE FROM sample WHERE id=2")
        assert deleted.result_kind == ExecutionResultKind.COMMAND
        assert len((await execute("SELECT * FROM sample")).rows) == 1
        await execute("DROP TABLE sample")
        assert pools.metrics()["leases"] == 0 and reader_pools.metrics()["leases"] == 0
    finally:
        await pools.close()
        await reader_pools.close()


async def test_mysql_single_statement_compound_ddl_and_session_reset(account_source):
    source, writer, _ = account_source
    pools = PoolRegistry(writer)
    connector, context = SQLConnector(pools), execution_context()

    async def execute(sql, parameters=None):
        return await connector.execute(
            source, SqlExecutionRequest(sql=sql, parameters=parameters or {}), context
        )

    try:
        await execute("SET @isolated_marker=123")
        payload = "value'; SELECT 99; --"
        bound = await execute(
            "SELECT :value AS first_parameter, :value AS repeated_parameter, '100%' AS percent_value",
            {"value": payload},
        )
        assert bound.rows == (
            {"first_parameter": payload, "repeated_parameter": payload, "percent_value": "100%"},
        )
        assert (await execute("SELECT ':literal' AS value /* :not_a_parameter */")).rows == (
            {"value": ":literal"},
        )
        assert (await execute("SELECT @isolated_marker AS marker")).rows == ({"marker": None},)
        await execute("USE information_schema")
        assert (await execute("SELECT DATABASE() AS db")).rows == ({"db": source.config.database},)
        await execute("CREATE PROCEDURE compound() BEGIN SELECT 1 AS n; SELECT 2 AS n; END")
        with pytest.raises(DomainError) as rejected:
            await execute(
                "CREATE TABLE should_not_exist(id INT); INSERT INTO should_not_exist VALUES(1)"
            )
        assert rejected.value.code == "DATABASE_SOURCE_REJECTED"
        assert (await execute("SHOW TABLES")).rows == ()
        await execute("DROP PROCEDURE compound")
    finally:
        await pools.close()


@pytest.mark.parametrize("account_source", ["sql", "doris"], indirect=True)
async def test_no_default_namespace_and_source_account_permission(account_source):
    source, writer, reader = account_source
    source = source.model_copy(
        update={"config": source.config.model_copy(update={"database": None})}
    )
    pools, readonly_pools = PoolRegistry(writer), PoolRegistry(reader)
    try:
        result = await SQLConnector(pools).execute(
            source, SqlExecutionRequest(sql="SELECT 1 AS n"), execution_context()
        )
        assert result.rows == ({"n": 1},)
        with pytest.raises(DomainError) as denied:
            await SQLConnector(readonly_pools).execute(
                source,
                SqlExecutionRequest(
                    sql=f"CREATE TABLE `{account_source[0].config.database}`.denied(id INT)"
                ),
                execution_context(),
            )
        assert denied.value.code == "DATABASE_SOURCE_PERMISSION_DENIED"
    finally:
        await pools.close()
        await readonly_pools.close()


async def test_mysql_truncation_does_not_drain_slow_tail(account_source):
    source, writer, _ = account_source
    pools = PoolRegistry(writer)
    try:
        started = time.monotonic()
        result = await SQLConnector(pools).execute(
            source,
            SqlExecutionRequest(
                sql="SELECT REPEAT('x',65536) AS payload, 0 AS pause UNION ALL SELECT REPEAT('y',65536),0 UNION ALL SELECT '',SLEEP(5)",
                max_rows=1,
                timeout_seconds=2,
            ),
            execution_context(),
        )
        assert result.truncated and len(result.rows) == 1
        assert result.completion_state == CompletionState.ACCEPTED
        assert time.monotonic() - started < 2
        assert pools.metrics()["leases"] == 0
    finally:
        await pools.close()


async def test_mysql_call_exposes_first_set_and_accepts_unread_later_set(account_source, caplog):
    source, writer, _ = account_source
    pools = PoolRegistry(writer)
    connector = SQLConnector(pools)
    try:
        await connector.execute(
            source,
            SqlExecutionRequest(
                sql="CREATE PROCEDURE multi_result() BEGIN SELECT 1 AS initial_value; SELECT REPEAT('x',65536) AS payload UNION ALL SELECT REPEAT('y',65536) UNION ALL SELECT SLEEP(5); END"
            ),
            execution_context(),
        )
        started = time.monotonic()
        result = await connector.execute(
            source,
            SqlExecutionRequest(sql="CALL multi_result()", timeout_seconds=2),
            execution_context(),
        )
        assert result.rows == ({"initial_value": 1},)
        assert result.completion_state == CompletionState.ACCEPTED and result.truncated
        assert time.monotonic() - started < 2
        assert "Error closing cursor" not in caplog.text
        assert pools.metrics()["leases"] == 0
    finally:
        await pools.close()
