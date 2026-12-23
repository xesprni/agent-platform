"""迁移、连接、失败隔离和状态格式的离线契约。真实读写并发另见双引擎集成测试。"""

import asyncio
import json
import shutil
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import literal, select
from sqlalchemy.dialects import mssql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.adapters.agent_runtime.sqlserver_models import PendingWrite
from agent_platform.adapters.agent_runtime.state_json import compare, metadata_json
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.engine import DatabaseEngine, application_url, odbc_string
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.migration_plan import revision_chain, revisions
from agent_platform.bootstrap.schema import SchemaError, explicit_url
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaState
from agent_platform.bootstrap.sqlserver import PlatformCompiler

TARGET = "mssql+aioodbc://user:%20sample%7D%3B%20@host:1433/app"


@pytest.mark.parametrize("sqlserver", [False, True])
def test_current_schema_changes_do_not_rewrite_revision_history(
    tmp_path: Path, sqlserver: bool
) -> None:
    root = tmp_path / "sql"
    shutil.copytree(Path(__file__).resolve().parents[2] / "sql", root)
    prefix = "sqlserver/" if sqlserver else ""
    original = revisions(sqlserver)
    expected_baseline = (
        "bf55d7fd023780016d8a7c5c627c5a1c289cbfbd65d1b4173ec4cb6e001855e6"
        if sqlserver
        else "d6e5688081b9edc76485f7686a8c2c8cbc9247da5ef4b61644dfa09020c663d6"
    )
    assert original[0].checksum == expected_baseline
    assert original[6].checksum == (
        "01465191e01215c25c97f0490c13b363dadf248ced317f2b8064f5eb00fb2cfa"
        if sqlserver
        else "5bce87e07d66ed8308ddedcb19fe7bd0b5aeda087ad73f69376c1d2f03138cfb"
    )
    for version in ("v7", "v7/legacy"):
        resource = root / "revisions" / version / "state.sql"
        content = resource.read_bytes()
        resource.write_bytes(content + b" ")
        with pytest.raises(SchemaError, match="不可变迁移校验和"):
            revision_chain(root, sqlserver)
        resource.write_bytes(content)
    assert (
        original[4].checksum == "5d603b077f8bbae087ad5854bf1a4b61afae14ddcc5c044c1ba45f1dc23ced8c"
    )
    (root / f"{prefix}schema.sql").write_text("-- 下一版本的全量建表")
    (root / "migration_checksums.json").write_text("{}")
    assert revision_chain(root, sqlserver) == original
    (root / "revisions" / "v1-v6" / f"{prefix}schema.sql").write_text("-- 篡改旧脚本")
    with pytest.raises(SchemaError, match="不可变迁移校验和"):
        revision_chain(root, sqlserver)
    (root / "revisions" / "checksums.json").write_text("{}")
    with pytest.raises(SchemaError, match="清单校验和"):
        revision_chain(root, sqlserver)


def test_pending_write_cluster_key_is_scoped_to_thread_first() -> None:
    pk = PendingWrite.__table__.primary_key
    assert pk.name == "pk_lg_write"
    assert tuple(pk.columns.keys()) == (
        "thread_id",
        "namespace_hash",
        "checkpoint_id",
        "task_id",
        "position",
    )


@pytest.mark.parametrize("bad", [";", "{", "}", "="])
def test_odbc_connection_fields_reject_delimiters(bad: str) -> None:
    for target in (
        TARGET + bad,
        TARGET + "?HostNameInCertificate=test" + bad,
        TARGET.replace("host:1433", "") + "?dsn=test" + bad,
    ):
        with pytest.raises(ValueError, match="非法字符"):
            application_url(target, DatabaseEngine.SQLSERVER)
    with pytest.raises(ValueError, match="LongAsMax"):
        application_url(TARGET + "?LongAsMax=no", DatabaseEngine.SQLSERVER)


def test_odbc_connection_and_blank_settings_preserve_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_DRIVER", " ")
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_DSN", " ")
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_ENGINE", "mssql")
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_URL", TARGET)
    settings = Settings(_env_file=None, secret_key="a" * 32, credential_key="b" * 32)
    assert settings.database_driver is None and settings.database_dsn is None
    url = explicit_url("AGENT_PLATFORM_DATABASE_URL")
    assert make_url(settings.database_url) == url
    assert "PWD={ sample}}; };" in odbc_string(url)
    assert "Server={host,1433};" in odbc_string(url)
    assert "LongAsMax={yes};" in odbc_string(url)
    options = PersistenceOptions.from_settings(settings)
    assert "sample" not in repr(options)
    assert options.max_connections == 4 and options.statement_timeout_seconds == 30


@pytest.mark.parametrize(
    "code", [0, -1, -2, 64, 121, 233, 10053, 10054, 10060, 40197, 40501, 40613]
)
def test_odbc_diagnostics_distinguish_native_code_from_user_values(code: int) -> None:
    error = DBAPIError(
        None, None, Exception("HY000", f"key (1205); other ({code}) (SQLExecDirectW); second (42)")
    )
    assert DatabaseErrors.code(error) == code and DatabaseErrors.connection_lost(error)
    assert not DatabaseErrors.is_lock(error)
    assert DatabaseErrors.code(Exception("HY000", f"detail ({code})  ")) == code


def test_sqlstate_retries_and_sdk_diagnostics_are_sanitized() -> None:
    for state in ("08S01", "08001", "HYT00", "HYT01"):
        assert DatabaseErrors.connection_lost(Exception(state, "unavailable"))
    assert not DatabaseErrors.is_lock(Exception(1222, "mysql"))
    assert DatabaseErrors.is_lock(Exception("40001", "deadlock (1205)"))
    assert DatabaseErrors.is_lock(Exception("HY000", "timeout (1222)"))
    assert not DatabaseErrors.is_lock(Exception("23000", "user (1205); duplicate (2627)"))
    for code in (229, 262, 297, 916, 4060, 18456):
        report = SdkSchemaService._error_report(Exception("42000", f"secret ({code}) (SQLExecute)"))
        assert "权限不足" in report.detail and "secret" not in report.detail
    for error in (
        SchemaError("secret"),
        Exception("42000", "secret (207)"),
        Exception("42000", "secret (208)"),
    ):
        report = SdkSchemaService._error_report(error)
        assert report.state == SdkSchemaState.INCONSISTENT and "secret" not in report.detail


@pytest.mark.parametrize("failure", [asyncio.CancelledError(), RuntimeError("原始异常")])
async def test_migration_error_invalidates_without_release_or_masking(
    failure: BaseException,
) -> None:
    engine = MagicMock()
    engine.dialect.name = "mysql"
    engine.url.database = "test"
    conn = engine.connect.return_value.__aenter__.return_value
    conn.scalar = AsyncMock(return_value=1)
    conn.commit = AsyncMock()
    conn.invalidate = AsyncMock(side_effect=RuntimeError("清理失败"))
    with patch(
        "agent_platform.bootstrap.migration_lock._release", new_callable=AsyncMock
    ) as release:
        with pytest.raises(type(failure)) as caught:
            async with migration_lock(engine, 1):
                raise failure
        assert caught.value is failure
        release.assert_not_awaited()
        conn.invalidate.assert_awaited_once()


@pytest.mark.parametrize(("seconds", "name"), [(-1, "test"), (0, "")])
async def test_unsafe_lock_does_not_connect(seconds: int, name: str) -> None:
    engine = MagicMock()
    engine.dialect.name = "mysql"
    engine.url.database = name
    with pytest.raises(SchemaError):
        async with migration_lock(engine, seconds):
            pytest.fail("无效锁不应进入临界区")
    engine.connect.assert_not_called()


async def test_failed_setup_disposes_state_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = MagicMock()
    engine.url.database = "test"
    engine.dispose = AsyncMock()
    factory = AgentPersistenceFactory(PersistenceOptions(database_url=TARGET))
    monkeypatch.setattr(factory, "open", AsyncMock())
    factory._state_engine = engine
    monkeypatch.setattr(
        SdkSchemaService, "initialize", AsyncMock(side_effect=RuntimeError("初始化失败"))
    )
    with pytest.raises(RuntimeError, match="初始化失败"):
        await factory.setup()
    engine.dispose.assert_awaited_once()
    assert factory._state_engine is None


@pytest.mark.parametrize("term", ["[", "]", "[^a]", "%", "_", "/"])
def test_cached_sqlserver_like_escapes_brackets_in_sql(term: str) -> None:
    dialect = mssql.dialect()
    dialect.statement_compiler = PlatformCompiler
    for operation in ("contains", "startswith", "endswith"):
        stmt = select(literal(1)).where(getattr(literal("值"), operation)(term, autoescape=True))
        compiled = stmt.compile(dialect=dialect)
        assert "replace(" in str(compiled).lower() and "N'/['" in str(compiled)
        assert "ESCAPE '/'" in str(compiled)
        assert (
            term.replace("/", "//").replace("_", "/_").replace("%", "/%")
            in compiled.params.values()
        )


def test_strict_json_metadata_and_store_comparison() -> None:
    class Label(Enum):
        VALID = "有效"

    class Details(BaseModel):
        identifier: UUID
        timestamp: datetime
        cost: Decimal
        label: Label

    row = Details(
        identifier=UUID(int=1),
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        cost=Decimal("0.010"),
        label=Label.VALID,
    )
    assert json.loads(metadata_json(row)) == {
        "identifier": str(UUID(int=1)),
        "timestamp": "2026-01-01T00:00:00+00:00",
        "cost": "0.010",
        "label": "有效",
    }
    for invalid in (float("nan"), float("inf"), Decimal("NaN")):
        with pytest.raises(ValueError):
            metadata_json({"value": invalid})
    assert not compare({"v": [True]}, {"v": [1]})
    assert not compare(1.0, {"$eq": 1})
    assert not compare("3", {"$gt": 1})
    with pytest.raises(ValueError):
        compare(1, {"$unknown": 1})


def test_maintenance_entry_and_celery_log_only_public_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_platform.bootstrap import perf_backfill
    from agent_platform.shared.contracts import DomainError

    monkeypatch.setenv("AGENT_PLATFORM_SECRET_KEY", "u" * 32)
    monkeypatch.setenv("AGENT_PLATFORM_CREDENTIAL_KEY", "key")
    from agent_platform.entrypoints.worker import celery_app

    failure = DBAPIError(
        "secret_statement", None, Exception("42000", "secret_target (262) (SQLExecute)")
    )
    monkeypatch.setattr(perf_backfill, "main", AsyncMock(side_effect=failure))
    with pytest.raises(SystemExit, match="262") as stopped:
        perf_backfill.run()
    assert "secret" not in str(stopped.value)
    monkeypatch.setattr(
        celery_app, "_prepare_database", AsyncMock(side_effect=DomainError("SDK", "请核对结构"))
    )
    with pytest.raises(SystemExit, match="请核对结构"):
        celery_app.prepare_database()


def test_container_does_not_launch_supervisor_when_prepare_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    from agent_platform.entrypoints import container_start

    launch = MagicMock()
    monkeypatch.setattr(container_start.supervisord, "main", launch)
    monkeypatch.setattr(
        container_start, "prepare_database", AsyncMock(side_effect=SchemaError("迁移被拒绝"))
    )
    assert container_start.main() == 1
    error = capsys.readouterr().err
    assert "应用库迁移或结构检查失败" in error and "迁移被拒绝" not in error
    launch.assert_not_called()


async def test_lost_session_must_not_release_on_reconnected_handle() -> None:
    engine = MagicMock()
    engine.dialect.name = "mysql"
    engine.url.database = "test"
    conn = engine.connect.return_value.__aenter__.return_value
    conn.scalar = AsyncMock(return_value=1)
    conn.commit = AsyncMock()
    conn.invalidate = AsyncMock()
    with patch(
        "agent_platform.bootstrap.migration_lock._release", new_callable=AsyncMock
    ) as release:
        with pytest.raises(SchemaError, match="已断开"):
            async with migration_lock(engine, 1):
                conn.invalidated = True
        release.assert_not_awaited()
        conn.invalidate.assert_awaited_once()
