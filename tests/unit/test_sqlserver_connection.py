"""SQL Server 连接的离线契约；不假设本机安装 ODBC 驱动或真实实例。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.sql import (
    SQLConnector,
    SQLFailurePolicy,
    validate_read_query,
)
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolResource
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.policies.data_operation_validation import validate_data_operation
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import DomainError, ExecutionContext, InputRejectedError


def sqlserver_source(**config: object) -> ConnectionSnapshot:
    return ConnectionSnapshot.model_validate(
        {
            "id": "sqlserver-source",
            "revision": 1,
            "kind": "sqlserver",
            "config": {"host": "sqlserver.example.invalid", "port": 1433, **config},
        }
    )


def test_sqlserver_connection_configuration_is_strict_and_read_only() -> None:
    command = CreateConnectionCommand(
        name="SQL Server",
        kind="sqlserver",
        config={"host": "sqlserver.example.invalid", "database": "review"},
        credential={"username": "reader", "password": "secret"},
    )
    assert command.kind == "sqlserver"
    with pytest.raises(ValidationError):
        CreateConnectionCommand(
            name="bad-ca",
            kind="sqlserver",
            config={"host": "sqlserver.example.invalid", "ca_file": "/tmp/ca.pem"},
            credential={"username": "reader", "password": "secret"},
        )
    with pytest.raises(ValidationError):
        CreateConnectionCommand(
            name="bad-host",
            kind="sqlserver",
            config={"host": "sqlserver.example.invalid;DROP DATABASE review"},
            credential={"username": "reader", "password": "secret"},
        )
    with pytest.raises(ValidationError):
        ConnectionSnapshot.model_validate(
            {"id": "missing-host", "revision": 1, "kind": "sqlserver", "config": {}}
        )

    query = validate_read_query(
        "SELECT TOP 5 [amount] FROM [dbo].[events] WHERE [id] = :event_id ORDER BY [amount]",
        dialect="tsql",
    )
    assert query.sql(dialect="tsql").startswith("SELECT TOP 5")
    validate_data_operation(
        DataOperation(
            connection_ref="db",
            query="SELECT TOP 1 [id] FROM [dbo].[events] WHERE [id] = :event_id",
            input_schema={},
            output_schema={},
        ),
        sqlserver_source(),
    )


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM [dbo].[events]",
        "SELECT [id] INTO [dbo].[copy] FROM [dbo].[events]",
        "SELECT * FROM OPENROWSET('SQLNCLI', 'server', 'SELECT 1')",
        "SELECT * FROM sys.fn_get_audit_file('\\\\attacker\\share\\*.sqlaudit', DEFAULT, DEFAULT)",
        "SELECT * FROM sys.dm_os_file_exists('C:/secret')",
        "SELECT * FROM OPENXML(@h, '/a')",
        "SELECT * FROM master.dbo.xp_fileexist('C:/secret')",
        "SELECT [id] FROM [dbo].[events] WITH (SERIALIZABLE)",
        "SELECT [id] FROM [dbo].[events] WITH (PAGLOCK)",
        "SELECT [id] FROM [dbo].[events] (XLOCK, ROWLOCK)",
        "WITH x AS (SELECT 1 AS id) SELECT * FROM x OPTION (MAXRECURSION 0)",
        "SELECT [id] FROM [dbo].[events] ORDER BY [id] OFFSET 0 ROWS FETCH NEXT 999999 ROWS ONLY",
        "SELECT TOP 5 PERCENT [id] FROM [dbo].[events]",
        "SELECT TOP 5 WITH TIES [id] FROM [dbo].[events] ORDER BY [id]",
        "SELECT TOP (:n) [id] FROM [dbo].[events]",
        "SELECT [id] FROM [dbo].[events] CROSS APPLY sys.dm_os_enumerate_filesystem('C:/', '*')",
        "SELECT [id] FROM [dbo].[events] OUTER APPLY master.dbo.xp_dirtree('C:/')",
        "SELECT * FROM sys.dm_exec_requests",
        "SELECT * FROM master.sys.sql_logins",
        "SELECT * FROM sys.configurations",
        "WITH x AS (SELECT TOP 5 PERCENT [id] FROM [dbo].[events]) SELECT * FROM x",
        "WITH x AS (SELECT TOP (:n) [id] FROM [dbo].[events]) SELECT * FROM x",
        "SELECT TOP (:n + 0) [id] FROM [dbo].[events]",
        "SELECT TOP (SELECT 10) [id] FROM [dbo].[events]",
        "SELECT * FROM sysobjects",
        "SELECT * FROM dbo.sysobjects",
        "SELECT * FROM dbo.sysusers",
        "SELECT * FROM [other_db].[dbo].[secrets]",
        "SELECT * FROM OPENJSON('{}')",
        "SELECT * FROM [dbo].[events] FOR BROWSE",
        "SELECT 1; SELECT 2",
    ],
)
def test_sqlserver_read_query_rejects_writes_external_sources_and_batches(sql: str) -> None:
    with pytest.raises(InputRejectedError):
        validate_read_query(sql, dialect="tsql")


def test_sqlserver_pool_uses_aioodbc_without_leaking_credentials(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def allow_test_host(host, port, *, allowlist=()):
        return ("203.0.113.10",)

    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.validate_resolved_host", allow_test_host
    )

    class Engine:
        async def dispose(self) -> None:
            return None

    def create_engine(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return Engine()

    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.create_async_engine", create_engine
    )
    import asyncio

    async def create() -> None:
        result = await DefaultPoolFactory().create(
            sqlserver_source(tls=True, connect_timeout_seconds=2.1),
            Credential(generation="7", username="reader", password="private-secret"),
        )
        try:
            url = captured["url"]
            assert url.drivername == "mssql+aioodbc"
            assert url.query["driver"] == "ODBC Driver 18 for SQL Server"
            assert "private-secret" not in str(url.render_as_string(hide_password=True))
            assert callable(captured["async_creator"])
            creator = captured["async_creator"]
            connect_string = next(
                cell.cell_contents
                for cell in creator.__closure__ or ()
                if isinstance(cell.cell_contents, str) and "DRIVER=" in cell.cell_contents
            )
            assert "DRIVER={ODBC Driver 18 for SQL Server}" in connect_string
            assert "Server={203.0.113.10,1433}" in connect_string
            assert "Encrypt=yes" in connect_string
            assert "TrustServerCertificate=no" in connect_string
            assert "ApplicationIntent=ReadOnly" in connect_string
            assert "PWD={private-secret}" in connect_string
        finally:
            await result.close()

    asyncio.run(create())


def test_sqlserver_pool_rejects_empty_credentials() -> None:
    async def create() -> None:
        with pytest.raises(DomainError) as caught:
            await DefaultPoolFactory().create(
                sqlserver_source(), Credential(generation="7", username=None, password=None)
            )
        assert caught.value.code == "SQLSERVER_CREDENTIAL_REQUIRED"

    import asyncio

    asyncio.run(create())


@pytest.mark.parametrize("field", ["username", "password"])
def test_credentials_reject_odbc_control_characters(field: str) -> None:
    values = {"username": "reader", "password": "secret"}
    values[field] = "bad\x00\nvalue"
    with pytest.raises(ValidationError):
        CreateConnectionCommand(
            name="SQL Server",
            kind="sqlserver",
            config={"host": "sqlserver.example.invalid"},
            credential=values,
        )


async def test_sqlserver_query_uses_top_budget_and_stream_truncation() -> None:
    captured: dict[str, object] = {}

    class Cursor:
        def keys(self):
            return ["id"]

        async def mappings(self):
            for value in (1, 2, 3):
                yield {"id": value}

    class Handle:
        def stream(self, statement, parameters):
            captured["sql"] = str(statement)
            captured["parameters"] = parameters

            @asynccontextmanager
            async def stream_context():
                yield Cursor()

            return stream_context()

        async def invalidate(self):
            return None

    class Engine:
        @asynccontextmanager
        async def connect(self):
            yield Handle()

    class Pools:
        @asynccontextmanager
        async def lease(self, connection, context):
            yield PoolResource(engine=Engine())

    context = ExecutionContext(
        tenant_id="tenant",
        actor_id="actor",
        run_id="run",
        deadline=datetime.now(UTC) + timedelta(seconds=10),
        as_of_time=datetime.now(UTC),
        attempt_token="attempt",
    )
    result = await SQLConnector(Pools()).query(
        sqlserver_source(),
        QueryRequest(
            sql="SELECT [id] FROM [dbo].[events] WHERE [id] = :event_id ORDER BY [id]",
            parameters={"event_id": 7},
            max_rows=2,
        ),
        context,
    )
    assert "SELECT TOP 3" in captured["sql"]
    assert " LIMIT " not in captured["sql"]
    assert captured["parameters"] == {"event_id": 7}
    assert result.truncated and result.value["rows"] == [{"id": 1}, {"id": 2}]


@pytest.mark.parametrize(
    ("sqlstate", "expected"),
    [
        ("42000", "SQL_SOURCE_REJECTED"),
        ("08S01", "SOURCE_UNAVAILABLE"),
        ("HYT00", "SOURCE_UNAVAILABLE"),
        ("S1T00", "SOURCE_UNAVAILABLE"),
    ],
)
def test_sqlserver_sqlstate_is_classified_without_error_text(sqlstate: str, expected: str) -> None:
    error = OperationalError("private SQL", {}, Exception(sqlstate, "private source detail"))
    assert SQLFailurePolicy.classify(error) == expected

