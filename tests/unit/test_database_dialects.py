"""离线覆盖配置拒绝、驱动分类、锁翻译与打包资源。数据库行为另由真实集成验证。"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import String, UniqueConstraint, cast, func, select
from sqlalchemy.dialects import mssql, mysql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.ddl import UPGRADES, sqlserver_metadata, upgrade_steps
from agent_platform.bootstrap.engine import ODBC_DRIVER, DatabaseEngine, application_url
from agent_platform.bootstrap.migration_plan import revisions, sql_resources
from agent_platform.bootstrap.sqlserver import LockHints, PlatformCompiler
from agent_platform.modules.kafka_triggers.models import KafkaTopicSubscription
from agent_platform.modules.runs.models import Run

MYSQL = "mysql+asyncmy://user:private@host/database"
SQLSERVER = "mssql+aioodbc://user:private@host:1433/database"


def test_defaults_dsn_and_engine_aliases() -> None:
    with patch.dict(
        "os.environ",
        {"AGENT_PLATFORM_SECRET_KEY": "x" * 32, "AGENT_PLATFORM_CREDENTIAL_KEY": "secret"},
        clear=True,
    ):
        assert Settings(_env_file=None).database_engine is DatabaseEngine.MYSQL
        assert Settings(_env_file=None, database_url=MYSQL).database_url == MYSQL
        for name in ("mssql", "sqlserver"):
            settings = Settings(_env_file=None, database_engine=name, database_dsn=SQLSERVER)
            url = make_url(settings.database_url)
            assert url.query["driver"] == ODBC_DRIVER
            assert url.query["Encrypt"] == "yes" and url.query["TrustServerCertificate"] == "no"
            assert settings.database_auto_migrate and "user:private" not in repr(settings)
        with pytest.raises(ValidationError, match="DATABASE_DSN"):
            Settings(_env_file=None, database_url=MYSQL, database_dsn=SQLSERVER)
    dsn = application_url(
        "mssql+aioodbc://user:private@/database?dsn=platform", DatabaseEngine.SQLSERVER
    )
    assert make_url(dsn).query["dsn"] == "platform"


@pytest.mark.parametrize(
    ("engine", "value"),
    [
        ("mysql", SQLSERVER),
        ("sqlserver", MYSQL),
        ("sqlserver", "mssql+aioodbc://user:private@host"),
        ("sqlserver", SQLSERVER + "?driver=unexpected"),
        ("sqlserver", SQLSERVER + "?Encrypt=no"),
        ("sqlserver", SQLSERVER + "?odbc_connect=PWD%3Dprivate"),
        ("sqlserver", SQLSERVER + "?dsn=duplicate"),
        ("sqlserver", "mssql+pyodbc://user:private@host/db"),
        ("mysql", "sqlite:///private"),
    ],
)
def test_invalid_database_configuration_is_redacted(engine: str, value: str) -> None:
    with pytest.raises(ValueError) as failure:
        application_url(value, DatabaseEngine(engine))
    assert "private" not in str(failure.value)


@pytest.mark.parametrize("code", [1062, 1205, 1213, 1222, 2601, 2627, 229])
def test_driver_error_numbers(code: int) -> None:
    native = (
        Exception(code, "failure")
        if code in {1062, 1213}
        else Exception("23000", f"row (42) ({code}) (SQLExecDirectW)")
    )
    error = DBAPIError(None, None, native)
    assert DatabaseErrors.code(error) == code
    assert (code in DatabaseErrors.DUPLICATE) == (code in {1062, 2601, 2627})
    assert (code in DatabaseErrors.LOCK) == (code in {1205, 1213, 1222})


def test_sqlserver_lock_clock_pagination_and_unicode() -> None:
    dialect = mssql.dialect()
    dialect.statement_compiler = PlatformCompiler
    dialect._supports_offset_fetch = True
    statement = (
        select(
            Run.id, func.utc_timestamp(6), cast(Run.bundle, String), func.lower(func.hex(Run.uid))
        )
        .order_by(Run.id)
        .offset(2)
        .limit(10)
    )
    for locked, hint in (
        (statement.with_for_update(), LockHints.UPDATE),
        (statement.with_for_update(read=True), LockHints.SHARED),
        (statement.with_for_update(skip_locked=True), LockHints.SKIP),
    ):
        sql = str(locked.compile(dialect=dialect))
        assert hint in sql and "SYSUTCDATETIME()" in sql and "NVARCHAR(MAX)" in sql
        assert "CONVERT(VARCHAR(32)" in sql and " OFFSET " in sql and " FETCH " in sql
    subscription = select(KafkaTopicSubscription)
    assert LockHints.EXCLUSIVE in str(subscription.with_for_update().compile(dialect=dialect))
    assert LockHints.SHARED in str(subscription.with_for_update(read=True).compile(dialect=dialect))
    assert "ROWLOCK" not in LockHints.SKIP
    assert "FOR UPDATE SKIP LOCKED" in str(
        statement.with_for_update(skip_locked=True).compile(dialect=mysql.dialect())
    )


def test_all_nullable_uniques_filtered_and_index_widths_bounded() -> None:
    converted = sqlserver_metadata()
    assert converted.tables.keys() == Base.metadata.tables.keys()
    for table in converted.tables.values():
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                assert all(not column.nullable for column in constraint.columns)
        for index in (*table.indexes, *table.constraints):
            width = 0
            for column in index.columns:
                if isinstance(column.type, String):
                    assert column.type.length is not None
                    width += column.type.length * 2
                else:
                    width += getattr(column.type, "length", None) or 8
                if getattr(index, "unique", False) and column.nullable:
                    assert f"{column.name} IS NOT NULL" in str(
                        index.dialect_options["mssql"]["where"]
                    )
            assert width <= (900 if index is table.primary_key else 1700)


def test_packaged_upgrade_plan_and_orm_are_identical() -> None:
    root = sql_resources()
    with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]), *sys.path]):
        from tools.migration_export import migration_artifacts

        generated = migration_artifacts(root.joinpath("schema.sql").read_bytes())
    assert generated["sqlserver/schema.sql"].startswith(b"SET QUOTED_IDENTIFIER ON;")
    for path, content in generated.items():
        assert root.joinpath(path).read_bytes() == content
    for sqlserver, dialect in ((True, mssql.dialect()), (False, mysql.dialect())):
        assert [item.version for item in revisions(sqlserver)] == list(range(1, 7))
        for plan in UPGRADES:
            assert all(step.sql for step in upgrade_steps(plan, dialect))
