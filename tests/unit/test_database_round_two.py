"""第二轮数据库回归。离线核对位置参数、预算、协议分类与容器停止路径。"""

import asyncio
import signal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import mssql

from agent_platform.adapters.agent_runtime.state_json import compare
from agent_platform.bootstrap import perf_backfill, schema
from agent_platform.bootstrap.config import MigrationOptions
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.migration_lock import (
    MigrationLockBusyError,
    MigrationLockLostError,
    statement_budget,
)
from agent_platform.bootstrap.migrations import _state_batches
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaState
from agent_platform.bootstrap.sqlserver import PlatformCompiler
from agent_platform.entrypoints import container_start
from agent_platform.entrypoints.runtime_health import CombinedHealthSettings
from agent_platform.modules.history.report_projection import ReportFactProjection
from agent_platform.modules.identity.schemas import Actor
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize("node_count", [4, 5])
async def test_report_counts_every_driver_placeholder(node_count):
    """捕获真实投影构建的第二条查询，展开 IN 和重复表达式后的绑定才是驱动参数量。"""
    nodes = [{"kind": "data", "config": {"operation_ref": f"op{i}"}} for i in range(node_count)]
    rows = [SimpleNamespace(id=i, nodes=nodes, trace=[], result={}) for i in range(10)]
    metadata = [SimpleNamespace(internal_id=row.id) for row in rows]
    actor = Actor(id="a", internal_id=1, tenant_id="t", username="a", permissions=frozenset())
    session = AsyncMock()
    session.get_bind = MagicMock()
    session.get_bind.return_value.dialect.name = "mssql"
    session.execute.side_effect = [SimpleNamespace(all=lambda: rows), StopAsyncIteration()]
    with pytest.raises(StopAsyncIteration):
        await ReportFactProjection(session)._facts(metadata, actor)
    query = session.execute.await_args.args[0]
    dialect = mssql.dialect(paramstyle="qmark")
    dialect.statement_compiler = PlatformCompiler
    compiled = query.compile(dialect=dialect, compile_kwargs={"render_postcompile": True})
    sql = str(compiled)
    assert sql.count("OPENJSON(v.doc)") == 2 * 10 * node_count
    assert len(compiled.positiontup) == sql.count("?") < 700
    assert "ISJSON(JSON_QUERY" not in sql


@pytest.mark.parametrize(("previous", "expected"), [(0, 0), (1, 10), (20, 20)])
async def test_statement_budget_restores_on_error(previous, expected):
    connection = MagicMock(invalidated=False)
    connection.dialect.name = "mssql"
    raw = SimpleNamespace(timeout=previous)
    connection.get_raw_connection = AsyncMock(
        return_value=SimpleNamespace(driver_connection=SimpleNamespace(closed=False, _conn=raw))
    )
    with pytest.raises(RuntimeError):
        async with statement_budget(connection, 10, extend=True):
            assert raw.timeout == expected
            raise RuntimeError
    assert raw.timeout == previous


async def test_cli_budgets_are_configured(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_STATEMENT_TIMEOUT_SECONDS", "13")
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_MIGRATION_STATEMENT_TIMEOUT_SECONDS", "42")
    assert MigrationOptions().database_migration_statement_timeout_seconds == 42
    for module in (schema, perf_backfill):
        with patch.object(module, "application_engine", side_effect=RuntimeError) as create:
            with pytest.raises(RuntimeError), patch.object(module, "explicit_url"):
                if module is schema:
                    await schema.run("preflight", MagicMock())
                else:
                    await perf_backfill.main()
            assert create.call_args.kwargs["statement_timeout"] == 13


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (MigrationLockBusyError, SdkSchemaState.INITIALIZING),
        (MigrationLockLostError, SdkSchemaState.UNAVAILABLE),
        (schema.SchemaError, SdkSchemaState.INCONSISTENT),
    ],
)
def test_sdk_lock_and_schema_classification(kind, expected):
    report = SdkSchemaService._error_report(kind("private"))
    assert report.state == expected and "private" not in report.detail


def test_go_only_splits_whole_lines():
    assert _state_batches(" GO \r\nSELECT 'GO';\r\n go\r\n GO \n-- GO\n  Go\n") == [
        "SELECT 'GO';",
        "-- GO",
    ]
    assert _state_batches("\nGO\r\n\tgo\n") == []


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_pid_one_cancels_and_awaits_cleanup(signum, monkeypatch, capsys):
    handlers = {}
    cleaned = []

    async def prepare():
        try:
            handlers[signum]()
            handlers[signum]()
            await asyncio.sleep(0)
        finally:
            await asyncio.sleep(0)
            cleaned.append(True)

    monkeypatch.setattr(container_start, "prepare_database", prepare)
    with (
        patch.object(
            asyncio.SelectorEventLoop, "add_signal_handler", side_effect=handlers.__setitem__
        ),
        patch.object(asyncio.SelectorEventLoop, "remove_signal_handler", side_effect=handlers.pop),
        patch.object(container_start.supervisord, "main") as launch,
    ):
        assert container_start.main() == 1
    assert "已取消数据库准备" in capsys.readouterr().err
    assert cleaned == [True] and not handlers
    launch.assert_not_called()


@pytest.mark.parametrize("failure", [RuntimeError("private"), DomainError("SDK", "private")])
def test_pid_one_never_prints_driver_diagnostics(failure, monkeypatch, capsys):
    monkeypatch.setattr(container_start, "prepare_database", AsyncMock(side_effect=failure))
    with patch.object(container_start.supervisord, "main") as launch:
        assert container_start.main() == 1
    err = capsys.readouterr().err
    assert "组合容器启动终止" in err and "private" not in err
    launch.assert_not_called()


@pytest.mark.parametrize("seconds", [0, 7201])
def test_startup_grace_is_bounded(seconds):
    with pytest.raises(ValidationError):
        CombinedHealthSettings(startup_grace_seconds=seconds)


@pytest.mark.parametrize(
    ("op", "value", "bound"), [("$gt", 2, 1.5), ("$gte", 1.0, 1), ("$lt", 1.5, 2), ("$lte", 1, 1.0)]
)
def test_store_numeric_ranges_exclude_boolean_and_text(op, value, bound):
    assert compare(value, {op: bound})
    assert not compare(str(value), {op: bound})
    assert not compare(value, {op: str(bound)})
    assert not compare(True, {op: 1})
    assert not compare(1, {op: False})


def test_odbc_diagnostic_ends_at_real_separator():
    assert (
        DatabaseErrors.code(
            Exception("23000", "key (1205) (SQLFake) user (2627) (SQLExecute); extra (0)")
        )
        == 2627
    )
    assert DatabaseErrors.code(Exception("HYT00", "timeout (-2) (SQLExecDirectW)  ")) == -2
    assert DatabaseErrors.code(Exception("23000", "(1205) (SQLFake) user")) is None


async def test_namespace_cursor_uses_last_encoded_row(monkeypatch):
    from langgraph.store.base import ListNamespacesOp

    from agent_platform.adapters.agent_runtime.sqlserver_store import SqlServerStore

    monkeypatch.setattr(SqlServerStore, "PAGE", 2)
    session = AsyncMock()
    session.scalars.side_effect = [
        SimpleNamespace(all=lambda: ['["a","b"]', '["a"]']),
        SimpleNamespace(all=lambda: ['["b"]']),
    ]
    store = SqlServerStore(MagicMock())
    assert await store._namespaces(session, ListNamespacesOp()) == [("a",), ("a", "b"), ("b",)]
    query = session.scalars.await_args.args[0].compile(dialect=mssql.dialect())
    assert "lg_store.namespace >" in str(query) and "OFFSET" not in str(query)
    assert '["a"]' in query.params.values()


async def test_split_fields_enforce_per_run_byte_limit():
    from agent_platform.modules.history.report_contracts import ReportLimits

    session = AsyncMock()
    session.get_bind = MagicMock()
    session.get_bind.return_value.dialect.name = "mssql"
    actor = Actor(id="a", internal_id=1, tenant_id="t", username="a", permissions=frozenset())
    first = '{"k": ["' + "界" * (ReportLimits.MAX_GRAPH_BYTES // 3 - 5) + '"]}'
    assert len(first.encode()) <= ReportLimits.MAX_GRAPH_BYTES
    for last in (None, '{"tail":["value"]}'):
        session.execute.side_effect = [
            SimpleNamespace(all=lambda data=data: [SimpleNamespace(id=1, fields=data)])
            for data in (first, last)
        ]
        result = await ReportFactProjection(session)._operation_fields(
            {1: [str(i) for i in range(65)]}, actor
        )
        assert result == {1: None}


def test_invalid_maintenance_budget_is_sanitized(monkeypatch, capsys):
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_STATEMENT_TIMEOUT_SECONDS", "private")
    monkeypatch.setattr("sys.argv", ["schema", "check"])
    with patch.object(schema, "explicit_url"):
        assert schema.main() == 1
    assert "private" not in capsys.readouterr().out
    with pytest.raises(SystemExit, match="配置无效") as error:
        perf_backfill.run()
    assert "private" not in str(error.value)


async def test_missing_projection_fragment_aborts_report():
    session = AsyncMock()
    session.get_bind = MagicMock()
    session.get_bind.return_value.dialect.name = "mssql"
    session.execute.return_value = SimpleNamespace(all=lambda: [])
    actor = Actor(id="a", internal_id=1, tenant_id="t", username="a", permissions=frozenset())
    with pytest.raises(DomainError) as error:
        await ReportFactProjection(session)._operation_fields({1: ["ref"]}, actor)
    assert error.value.code == "HISTORY_REPORT_NOT_FOUND"
