"""单库当前结构部署入口；只允许空库创建及只读检查，不升级或删除既有结构。

示例：显式设置 AGENT_PLATFORM_DATABASE_URL 后运行 ``python -m agent_platform.bootstrap.schema
create``，随后运行 ``check``。部署期间须保证单实例、无并发 DDL；MySQL DDL
不是可整笔回滚的事务，失败应保留现场，在另一个空库验证，不自动重试补表。
"""

import argparse
import asyncio
import os
import re
from typing import Final

from pydantic import ValidationError
from sqlalchemy import CheckConstraint, Index, MetaData, Table, UniqueConstraint, inspect
from sqlalchemy.engine import URL, Connection, Dialect, make_url
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.engine import application_engine
from agent_platform.bootstrap.models import load_models


class SchemaError(RuntimeError):
    """结构不匹配或目标不适合操作；消息不包含连接凭据或业务正文。"""


class SchemaDefaults:
    """锁版 SDK 自有表允许与项目表同库存在，不纳入项目模型或删除范围。"""

    SDK_TABLES: Final = frozenset(
        {
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
            "checkpoint_migrations",
            "store",
            "store_migrations",
        }
    )


_LEGACY_UTF8MB4_COLLATIONS: Final = frozenset({"utf8mb4_0900_ai_ci", "utf8mb4_unicode_ci"})


def explicit_url(variable: str) -> URL:
    """仅从明确环境变量读取选定引擎目标，不读 .env，不回退其他数据库。"""
    value = os.environ.get(variable)
    if variable == "AGENT_PLATFORM_DATABASE_URL":
        dsn = os.environ.get("AGENT_PLATFORM_DATABASE_DSN")
        if dsn is not None and not dsn.strip():
            dsn = None
        if value and dsn and value != dsn:
            raise SchemaError("DATABASE_URL 与 DATABASE_DSN 不能指向不同目标")
        value = value or dsn
    if not value:
        raise SchemaError(f"必须显式设置环境变量 {variable}")
    try:
        url = make_url(value)
    except Exception:
        raise SchemaError("数据库 URL 格式无效") from None
    if (
        url.drivername == "mssql+aioodbc"
        or os.getenv("AGENT_PLATFORM_DATABASE_ENGINE", "mysql") != "mysql"
    ):
        from agent_platform.bootstrap.engine import ODBC_DRIVER, DatabaseEngine, application_url

        try:
            engine = DatabaseEngine(os.getenv("AGENT_PLATFORM_DATABASE_ENGINE", "mysql"))
            return make_url(
                application_url(
                    value,
                    engine,
                    os.getenv("AGENT_PLATFORM_DATABASE_DRIVER", "").strip() or ODBC_DRIVER,
                )
            )
        except ValueError:
            raise SchemaError("请核对 SQL Server 引擎和显式地址") from None
    if os.getenv("AGENT_PLATFORM_DATABASE_DRIVER", "").strip() not in ("", "asyncmy"):
        raise SchemaError("MySQL 数据库驱动必须为 asyncmy")
    if (
        url.drivername != "mysql+asyncmy"
        or not url.host
        or not url.username
        or not url.database
        or url.query
    ):
        raise SchemaError("目标必须为无附加参数、明确库名的 mysql+asyncmy URL")
    return url


def create_schema(connection: Connection) -> None:
    """只向完全空的目标创建当前项目表，不包含 SDK setup、种子或版本标记。

    任意已有表/视图均拒绝，包括业务为空的旧结构；预检不代替部署互斥锁。
    调用方负责连接与事务生命周期，本方法不删除、不修改已有对象。
    """
    load_models()
    inspector = inspect(connection)
    if inspector.get_table_names() or inspector.get_view_names():
        raise SchemaError("创建结构必须使用全新空库；不会清除或修改已有数据")
    if connection.dialect.name == "mssql":
        from agent_platform.bootstrap.ddl import sqlserver_metadata

        sqlserver_metadata().create_all(connection, checkfirst=False)
    else:
        Base.metadata.create_all(connection, checkfirst=False)


def _type_name(column_type: object, dialect: Dialect) -> str:
    # 类型来自 SQLAlchemy TypeEngine；实际列对象的强类型入口见 table_signature。
    from sqlalchemy.types import TypeEngine

    if not isinstance(column_type, TypeEngine):
        raise SchemaError("结构类型无法识别")
    value = str(column_type.compile(dialect=dialect)).upper()
    value = re.sub(r"\b(INTEGER|INT)\b", "INT", value)
    value = re.sub(r"\b(BOOLEAN|BOOL)\b", "TINYINT", value)
    value = re.sub(r"\b(TINYINT|SMALLINT|MEDIUMINT|INT|BIGINT)\(\d+\)", r"\1", value)
    return re.sub(r"\s+(?:CHARACTER SET|COLLATE)\s+\w+", "", value)


def _default_value(column: object, dialect: Dialect) -> str | None:
    from sqlalchemy import Column

    if not isinstance(column, Column):
        raise SchemaError("结构列无法识别")
    default = column.server_default
    if default is None or (dialect.name == "mssql" and column.identity is not None):
        return None
    argument = getattr(default, "arg", None)
    if argument is None:
        raise SchemaError("不支持的服务端默认值类型")
    value = (
        argument
        if isinstance(argument, str)
        else str(argument.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))
    )
    value = value.strip()
    # MySQL 8.4 反射 JSON 字符串默认值时可能补充字符集引导符。
    value = re.sub(r"^_[A-Za-z0-9_]+(?=')", "", value)
    quoted_literal = False
    if len(value) >= 2 and value[0] == value[-1] == "'":
        # MySQL 反射对标量默认值补引号；保留空字符串及字面量大小写。
        value = value[1:-1].replace("''", "'")
        quoted_literal = True
    while value.startswith("(") and value.endswith(")"):
        depth = 0
        balanced = True
        for index, character in enumerate(value):
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0 and index != len(value) - 1:
                    balanced = False
                    break
                if depth < 0:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        value = value[1:-1].strip()
    value = re.sub(r"^_[A-Za-z0-9_]+(?=')", "", value)
    if not quoted_literal and len(value) >= 2 and value[0] == value[-1] == "'":
        value = value[1:-1].replace("''", "'")
        quoted_literal = True
    if not quoted_literal and value.upper() == "NULL":
        # 显式 DEFAULT NULL 与 MySQL 反射的缺省 None 语义相同。
        return None
    if not quoted_literal and "(" in value:
        # 函数表达式的大小写和空白由 MySQL 反射器决定，比较时归一化。
        value = re.sub(r"\s+", "", value).upper()
    return value


def _normalize_check(value: object) -> str:
    """归一化 MySQL 反射对检查约束补充的括号、引号和大小写。"""
    text_value = re.sub(r"`([^`]+)`", r"\1", str(value))
    text_value = re.sub(r"\s+", " ", text_value).strip()
    while text_value.startswith("(") and text_value.endswith(")"):
        depth = 0
        balanced = True
        for index, character in enumerate(text_value):
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0 and index != len(text_value) - 1:
                    balanced = False
                    break
                if depth < 0:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        text_value = text_value[1:-1].strip()
    return text_value.upper()


def _index_signature(
    index: Index, dialect: Dialect
) -> tuple[str, tuple[str, ...], bool, tuple[int | None, ...], str]:
    """保留索引表达式、顺序与前缀长度；BTREE 是 MySQL 默认索引实现。"""
    configured = index.dialect_options["mysql"].get("length")
    lengths: list[int | None] = []
    for column in index.columns:
        length = configured.get(column.name) if isinstance(configured, dict) else configured
        if length is not None and not isinstance(length, int):
            raise SchemaError("索引前缀长度类型无效")
        lengths.append(length)
    expressions = tuple(
        dialect.identifier_preparer.quote(expression)
        if isinstance(expression, str)
        else str(
            expression.compile(
                dialect=dialect, compile_kwargs={"include_table": False, "literal_binds": True}
            )
        ).removesuffix(" ASC")
        for expression in index.expressions
    )
    using = index.dialect_options["mysql"].get("using") or "BTREE"
    return str(index.name), expressions, bool(index.unique), tuple(lengths), str(using).upper()


def table_signature(table: Table, dialect: Dialect) -> dict[str, object]:
    """按列名规范化完整列定义；保留主键/索引/FK内部顺序及全部行为属性。"""
    collation = table.dialect_options["mysql"].get("collate")
    columns = []
    for column in table.columns:
        type_name = _type_name(column.type, dialect)
        textual = type_name.startswith(
            ("VARCHAR", "CHAR", "TEXT", "LONGTEXT", "MEDIUMTEXT", "TINYTEXT")
        )
        columns.append(
            (
                column.name,
                type_name,
                column.nullable,
                column is table.autoincrement_column,
                _default_value(column, dialect),
                column.comment,
                (getattr(column.type, "collation", None) or collation) if textual else None,
                str(column.computed.sqltext) if column.computed is not None else None,
            )
        )
    indexes = {_index_signature(index, dialect) for index in table.indexes}
    indexes.update(
        (
            str(constraint.name),
            tuple(dialect.identifier_preparer.quote(column.name) for column in constraint.columns),
            True,
            tuple(None for _ in constraint.columns),
            "BTREE",
        )
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    )
    # InnoDB 会为没有左前缀覆盖索引的 FK 创建同名索引；前缀长度索引不能
    # 代替完整 FK 索引，不忽略任意额外索引或漏掉唯一性/排序/长度漂移。
    covered = [
        tuple(
            dialect.identifier_preparer.quote(column.name) for column in table.primary_key.columns
        )
    ]
    covered.extend(expressions for _, expressions, _, lengths, _ in indexes if not any(lengths))
    for constraint in sorted(table.foreign_key_constraints, key=lambda item: str(item.name)):
        columns_key = tuple(
            dialect.identifier_preparer.quote(element.parent.name)
            for element in constraint.elements
        )
        if not any(columns[: len(columns_key)] == columns_key for columns in covered):
            indexes.add(
                (
                    str(constraint.name),
                    columns_key,
                    False,
                    tuple(None for _ in columns_key),
                    "BTREE",
                )
            )
            covered.append(columns_key)
    foreign_keys = sorted(
        (
            str(constraint.name),
            tuple(element.parent.name for element in constraint.elements),
            tuple(element.target_fullname for element in constraint.elements),
            constraint.ondelete or "RESTRICT",
            constraint.onupdate or "RESTRICT",
        )
        for constraint in table.foreign_key_constraints
    )
    checks = sorted(
        (str(constraint.name), _normalize_check(constraint.sqltext))
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    )
    return {
        "columns": sorted(columns, key=lambda column: column[0]),
        "primary_key": tuple(column.name for column in table.primary_key.columns),
        "indexes": sorted(indexes),
        "foreign_keys": foreign_keys,
        "checks": checks,
        "comment": table.comment,
        "engine": table.dialect_options["mysql"].get("engine"),
        "collation": collation,
    }


def _legacy_collation_compatible(wanted: dict[str, object], actual: dict[str, object]) -> bool:
    """允许存量表仅保留已审核旧 utf8mb4 排序规则时启动。

    这是一个窄兼容窗口，不接受任何列类型、默认值、可空性、索引、外键、
    注释、引擎或检查约束变化。旧库的文本列继承已审核的
    ``utf8mb4_0900_ai_ci`` 或 ``utf8mb4_unicode_ci`` 时，MySQL 只改变比较规则，
    不改变存量正文的字节，因此只放行 ``columns`` 和 ``collation`` 两类差异。

    这不是通用漂移豁免。目标表必须是 ORM 明确要求 ``utf8mb4_bin`` 的表，且
    所有非排序规则结构逐项相同。
    """
    if wanted.get("collation") != "utf8mb4_bin":
        return False
    if actual.get("collation") not in _LEGACY_UTF8MB4_COLLATIONS:
        return False
    comparable_keys = {
        "primary_key",
        "indexes",
        "foreign_keys",
        "checks",
        "comment",
        "engine",
    }
    if any(wanted.get(key) != actual.get(key) for key in comparable_keys):
        return False
    expected_columns = wanted.get("columns")
    actual_columns = actual.get("columns")
    if not isinstance(expected_columns, list) or not isinstance(actual_columns, list):
        return False
    if len(expected_columns) != len(actual_columns):
        return False
    expected_by_name = {
        column[0]: column
        for column in expected_columns
        if isinstance(column, tuple) and len(column) >= 8
    }
    actual_by_name = {
        column[0]: column
        for column in actual_columns
        if isinstance(column, tuple) and len(column) >= 8
    }
    if len(expected_by_name) != len(expected_columns) or len(actual_by_name) != len(actual_columns):
        return False
    if set(expected_by_name) != set(actual_by_name):
        return False
    for name, expected in expected_by_name.items():
        actual_column = actual_by_name[name]
        if len(expected) < 8 or len(actual_column) < 8:
            return False
        if expected[:6] != actual_column[:6] or expected[7:] != actual_column[7:]:
            return False
        # Only textual columns may inherit the old table collation. A
        # non-textual column must retain the ORM's null collation marker.
        if expected[6] is None and actual_column[6] is not None:
            return False
        if expected[6] is not None and actual_column[6] not in {
            "utf8mb4_bin",
            *_LEGACY_UTF8MB4_COLLATIONS,
        }:
            return False
    return True


def check_schema(connection: Connection) -> None:
    """只读反射全部项目结构，允许已知 SDK 表；任何漂移均失败，不做自动修补。

    该检查用于离线部署核对和增量完成后的全量核验，不应放入每次 HTTP 健康探针请求；
    健康探针读取启动阶段的结果并单独执行轻量数据库、Redis 可达性检查。
    """
    load_models()
    inspector = inspect(connection)
    names = set(inspector.get_table_names())
    expected = set(Base.metadata.tables)
    names.discard("schema_migration")
    if connection.dialect.name == "mssql":
        from agent_platform.adapters.agent_runtime.sqlserver_models import StateBase
        from agent_platform.bootstrap.ddl import check_sqlserver, sqlserver_metadata

        if (
            expected - names
            or names - expected - set(StateBase.metadata.tables)
            or inspector.get_view_names()
        ):
            raise SchemaError("SQL Server 数据库表清单与当前 ORM 不一致")
        check_sqlserver(connection, sqlserver_metadata())
        return
    if (
        expected - names
        or names - expected - SchemaDefaults.SDK_TABLES
        or inspector.get_view_names()
    ):
        raise SchemaError("数据库表清单与当前 ORM 不一致")
    metadata = MetaData()
    metadata.reflect(connection, only=sorted(expected))
    for name, table in Base.metadata.tables.items():
        wanted = table_signature(table, connection.dialect)
        actual = table_signature(metadata.tables[name], connection.dialect)
        differences = [key for key in wanted if wanted[key] != actual[key]]
        if differences and not _legacy_collation_compatible(wanted, actual):
            raise SchemaError(f"表 {name} 与当前 ORM 不一致：{', '.join(differences)}")


async def run(action: str, url: URL) -> None:
    """连接明确目标并释放资源；不打印 URL 或底层数据库错误正文。"""
    from agent_platform.bootstrap.config import MigrationOptions

    engine = application_engine(
        url,
        pool_size=1,
        overflow=0,
        statement_timeout=MigrationOptions().database_statement_timeout_seconds,
    )
    try:
        if action == "preflight":
            from agent_platform.bootstrap.migrations import SchemaMigrator
            from agent_platform.bootstrap.schema import SchemaError as MigrationSchemaError

            try:
                await SchemaMigrator(engine, wait_seconds=0).preflight()
            except MigrationSchemaError as error:
                # -m 会把当前模块加载为 __main__，将导入模块的同类异常归一到 CLI。
                raise SchemaError(str(error)) from None
            return
        async with engine.begin() as connection:
            await connection.run_sync(create_schema if action == "create" else check_schema)
    finally:
        await engine.dispose()


def main() -> int:
    """退出码 0 表示成功，1 表示配置/结构/连接失败；参数错误返回 2。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "check", "preflight"))
    parser.add_argument("--url-env", default="AGENT_PLATFORM_DATABASE_URL")
    options = parser.parse_args()
    try:
        asyncio.run(run(options.action, explicit_url(options.url_env)))
    except ValidationError:
        print("数据库配置无效，请核对数据库预算")
        return 1
    except (SchemaError, SQLAlchemyError) as error:
        print(
            str(error)
            if isinstance(error, SchemaError)
            else "数据库结构操作失败；请检查明确目标和受保护配置"
        )
        return 1
    print("当前结构创建完成" if options.action == "create" else "当前结构检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
