"""业务 ORM 到 SQL Server 的结构投影和跨方言增量计划，导出工具与迁移器共用。"""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    DefaultClause,
    Index,
    MetaData,
    String,
    Unicode,
    UniqueConstraint,
    and_,
    func,
    select,
)
from sqlalchemy import (
    column as catalog_column,
)
from sqlalchemy import (
    table as catalog_table,
)
from sqlalchemy.dialects import mssql, mysql
from sqlalchemy.engine import Connection, Dialect
from sqlalchemy.schema import CreateColumn, CreateIndex, CreateTable, DropIndex

from agent_platform.adapters.agent_runtime.sqlserver_models import COLLATION
from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models


@lru_cache(maxsize=2)
def sqlserver_metadata(*, bots_only: bool = False) -> MetaData:
    """仅投影 DDL 副本，不影响同一进程的 MySQL 编译和平台 Session 引用检查。"""
    load_models()
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    from agent_platform.modules.bots.models import BOT_TABLES

    for original in Base.metadata.sorted_tables:
        if bots_only and original.name not in BOT_TABLES:
            continue
        table = original.to_metadata(metadata)
        for column in table.columns:
            kind = column.type
            if isinstance(kind, (JSON, String)):
                column.type = Unicode(getattr(kind, "length", None), collation=COLLATION)
            elif isinstance(kind, DateTime):
                column.type = mssql.DATETIME2(precision=6)
            elif isinstance(kind, mysql.LONGBLOB):
                column.type = mssql.VARBINARY(None)
            elif isinstance(kind, mysql.BIGINT):
                column.type = BigInteger()
            if isinstance(column.server_default, DefaultClause):
                default = str(column.server_default.arg)
                if default == "CURRENT_TIMESTAMP(6)":
                    column.server_default = DefaultClause(func.sysutcdatetime())
                elif default == "(UUID_TO_BIN(UUID()))":
                    column.server_default = DefaultClause(func.newid())
        # to_metadata 按集合复制复合唯一约束，重新按名称登记以稳定跨进程导出顺序。
        for constraint in sorted(tuple(table.constraints), key=lambda item: str(item.name)):
            if not isinstance(constraint, UniqueConstraint):
                continue
            nullable = [column.is_not(None) for column in constraint.columns if column.nullable]
            table.constraints.remove(constraint)
            if not nullable:
                table.append_constraint(
                    UniqueConstraint(*constraint.columns, name=str(constraint.name))
                )
            else:
                Index(
                    str(constraint.name),
                    *constraint.columns,
                    unique=True,
                    mssql_where=and_(*nullable),
                )
        for index in table.indexes:
            nullable = [column.is_not(None) for column in index.columns if column.nullable]
            if index.unique and nullable:
                index.dialect_options["mssql"]["where"] = and_(*nullable)
    return metadata


def render_ddl(metadata: MetaData, dialect: Dialect) -> bytes:
    """稳定编译建表和索引清单，禁止向 SQL 文件注入库名或环境选项。"""
    chunks = []
    for table in metadata.sorted_tables:
        chunks.append(str(CreateTable(table).compile(dialect=dialect)).strip())
        for index in sorted(table.indexes, key=lambda item: str(item.name)):
            chunks.append(str(CreateIndex(index).compile(dialect=dialect)).strip())
    return (
        ";\n\n".join("\n".join(line.rstrip() for line in chunk.splitlines()) for chunk in chunks)
        + ";\n"
    ).encode()


@dataclass(frozen=True)
class Upgrade:
    """每步独立探测后执行，特殊索引替换仅允许已知的旧定义。"""

    name: str
    columns: tuple[tuple[str, str], ...]
    indexes: tuple[str, ...]


UPGRADES: Final = (
    Upgrade(
        "perf_p0",
        (),
        (
            "ix_agent_thread_active_run",
            "ix_run_kind_status_deadline",
            "ix_run_status_lease",
            "ix_run_access_deadline_tenant_app",
        ),
    ),
    Upgrade(
        "perf_p1",
        (
            ("run", "agent_profile_ref"),
            ("result_delivery", "last_attempt_at"),
            ("result_delivery", "destination_uid"),
        ),
        (
            "ix_audit_category_resource_time",
            "ix_audit_category_time",
            "ix_result_delivery_created",
            "ix_result_delivery_destination",
            "ix_result_delivery_next",
            "ix_run_agent_profile",
            "ix_run_kind_status_created",
            "ix_run_policy_created",
            "ix_run_tenant_created",
        ),
    ),
    Upgrade(
        "perf_p2",
        (("policy_change", "schema_version"),),
        (
            "ix_change_policy_schema_created",
            "ix_change_schema_created",
        ),
    ),
)
REPLACED_INDEX: Final = "ix_run_tenant_created"
OLD_ORDER: Final = ("tenant_id", "created_at")


@dataclass(frozen=True)
class Step:
    """可单独补做的 DDL，索引列顺序为空时表示新增列。"""

    table: str
    name: str
    sql: str
    order: tuple[str, ...] = ()
    drop: bool = False


def upgrade_steps(plan: Upgrade, dialect: Dialect) -> Iterator[Step]:
    """SQLAlchemy 负责标识符和列定义，ADD COLUMN 使用两库均支持的 ADD 形式。"""
    metadata = sqlserver_metadata() if dialect.name == "mssql" else Base.metadata
    for table, name in plan.columns:
        definition = CreateColumn(metadata.tables[table].c[name]).compile(dialect=dialect)
        yield Step(
            table, name, f"ALTER TABLE {dialect.identifier_preparer.quote(table)} ADD {definition}"
        )
    indexes = {
        str(index.name): index
        for table_obj in metadata.tables.values()
        for index in table_obj.indexes
    }
    for name in plan.indexes:
        index = indexes[name]
        if index.table is None:
            raise ValueError("升级索引缺少表")
        table = index.table.name
        order = tuple(index.columns.keys())
        if name == REPLACED_INDEX:
            yield Step(
                table, name, str(DropIndex(index).compile(dialect=dialect)).strip(), OLD_ORDER, True
            )
        yield Step(table, name, str(CreateIndex(index).compile(dialect=dialect)).strip(), order)


def check_sqlserver(connection: Connection, metadata: MetaData) -> None:
    """反射列、IDENTITY、唯一性及过滤条件。驱动未反射时间精度，单独读取系统目录。"""
    from agent_platform.bootstrap.schema import SchemaError, table_signature

    actual = MetaData()
    actual.reflect(connection, only=sorted(metadata.tables))
    catalog = catalog_table(
        "COLUMNS",
        *(
            catalog_column(name)
            for name in (
                "TABLE_SCHEMA",
                "TABLE_NAME",
                "COLUMN_NAME",
                "DATETIME_PRECISION",
                "COLLATION_NAME",
            )
        ),
        schema="INFORMATION_SCHEMA",
    )
    attributes = {
        (name, key): (precision, collation)
        for _, name, key, precision, collation in connection.execute(
            select(catalog).where(catalog.c.TABLE_SCHEMA == connection.dialect.default_schema_name)
        )
    }
    for name, expected in metadata.tables.items():
        observed = actual.tables[name]
        for field in expected.columns:
            if field.name not in observed.c:
                raise SchemaError(f"表 {name} 缺列 {field.name}")
            precision, collation = attributes[name, field.name]
            if isinstance(field.type, mssql.DATETIME2):
                reflected = observed.c[field.name].type
                if isinstance(reflected, mssql.DATETIME2):
                    reflected.precision = precision
            if (
                isinstance(field.type, Unicode)
                and field.type.collation
                and field.type.collation != collation
            ):
                raise SchemaError(f"表 {name} 列 {field.name} 的排序规则不一致")
        # SQL Server 注释是额外扩展属性，DBA 安装脚本和 ADD COLUMN 无此属性。
        # 只投影 DDL 的实际列属性；MySQL 仍严格检查 COMMENT。
        wanted = table_signature(expected, connection.dialect)
        found = table_signature(observed, connection.dialect)
        for signature in (wanted, found):
            columns = signature["columns"]
            if not isinstance(columns, list):
                raise SchemaError("无法读取列信息")
            signature["columns"] = [item[:5] + item[6:] for item in columns]
        for key in ("columns", "primary_key", "indexes", "foreign_keys", "checks"):
            if wanted[key] != found[key]:
                raise SchemaError(f"表 {name} 与 SQL Server 模型不一致：{key}")
        for index in expected.indexes:
            reflected_index = next(item for item in observed.indexes if item.name == index.name)
            if _filter(index) != _filter(reflected_index):
                raise SchemaError(f"索引 {index.name} 的过滤条件不匹配")


def _filter(index: Index) -> str:
    """SQL Server 反射条件会增加方括号及外层括号，规范化固定的 IS NOT NULL 谓词。"""
    predicate = index.dialect_options["mssql"].get("where")
    if predicate is None:
        return ""
    if index.table is None:
        raise ValueError("过滤索引缺少表")
    return (
        str(predicate)
        .replace(f"{index.table.name}.", "")
        .translate(str.maketrans("", "", "[]()"))
        .lower()
    )


def bot_metadata(sqlserver: bool) -> MetaData:
    """只投影 v8 新增的表。旧表即使缺失也不能在增量步骤中静默重建。"""
    from agent_platform.modules.bots.models import BOT_TABLES

    load_models()
    if sqlserver:
        return sqlserver_metadata(bots_only=True)
    source = Base.metadata
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for name in BOT_TABLES:
        table = source.tables[name].to_metadata(metadata)
        # to_metadata 遍历无序集合。按名称重建唯一约束以固定编译顺序和回执。
        unique = sorted(
            (c for c in table.constraints if isinstance(c, UniqueConstraint)),
            key=lambda c: str(c.name),
        )
        for constraint in unique:
            table.constraints.remove(constraint)
            table.append_constraint(
                UniqueConstraint(*constraint.columns.keys(), name=constraint.name)
            )
    return metadata
