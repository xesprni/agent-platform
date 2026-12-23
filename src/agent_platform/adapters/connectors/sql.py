"""SQLAlchemy 异步数据连接器；旧只读查询与账号执行复用相同池。"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from functools import lru_cache

import sqlglot
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlglot import exp
from sqlglot.dialects.postgres import Postgres
from sqlglot.errors import ParseError
from sqlglot.generators.postgres import PostgresGenerator

from agent_platform.adapters.connectors.base import (
    ColumnMetadata,
    ConnectorResult,
    FetchRequest,
    QueryRequest,
    bounded_timeout,
    json_scalar,
)
from agent_platform.adapters.connectors.execution import (
    SqlAccountExecutor,
    SqlDriverResult,
    SqlExecutionRequest,
)
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.policies.compiler import canonical_json
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import (
    DomainError,
    ExecutionContext,
    InputRejectedError,
    ToolFeedbackError,
)


class PostgreSQLReadDialect(Postgres):
    """保留PostgreSQL方言，命名参数交由SQLAlchemy绑定而非渲染为DBAPI格式。"""
    class Generator(PostgresGenerator):
        """只改占位符输出，不拼接用户参数值或放宽只读AST。"""
        def placeholder_sql(self, expression: exp.Placeholder) -> str:
            name = expression.name
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise InputRejectedError("SQL_PARAMETER_MISMATCH", "只支持具名SQL参数")
            return f":{name}"


def validate_read_query(sql: str, *, dialect: str = "mysql") -> exp.Query:
    """只读结构防线；资源级授权由调用本适配器的 DataQueryService 完成。"""
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except ParseError as error:
        raise InputRejectedError("SQL_PARSE_ERROR", "SQL 无法按当前数据库方言解析") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise InputRejectedError("SQL_NOT_READ_ONLY", "仅允许单条 SELECT 查询")
    query = statements[0]
    forbidden = (exp.DDL, exp.DML, exp.Command, exp.Into, exp.Lock)
    tsql_unsafe_functions = {
        "openrowset",
        "openquery",
        "opendatasource",
        "openxml",
        "xp_cmdshell",
        "xp_fileexist",
        "sp_configure",
        "fn_get_audit_file",
        "dm_os_file_exists",
        "dm_os_enumerate_filesystem",
        "xp_dirtree",
        "fn_my_permissions",
        "dm_exec_sql_text",
        "dm_exec_requests",
        "sql_logins",
        "configurations",
    }
    tsql_unsafe_objects = {
        "sysobjects",
        "syscolumns",
        "sysindexes",
        "syscomments",
        "sysusers",
        "syslogins",
        "sysprocesses",
        "sysdatabases",
        "sysprotects",
    }
    for node in query.walk():
        if isinstance(node, forbidden):
            raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止写操作、导出或锁定")
        if isinstance(node, exp.Anonymous) and (
            node.name.lower()
            in {
                "pg_sleep",
                "pg_advisory_lock",
                "pg_try_advisory_lock",
                "pg_advisory_xact_lock",
                "dblink_exec",
                "sleep",
                "benchmark",
                "load_file",
                "get_lock",
                "release_lock",
                "http_get",
                "http_post",
            }
            or (
                dialect == "tsql"
                and (
                    node.name.lower() in tsql_unsafe_functions
                    or node.name.lower().startswith(("xp_", "sp_", "dm_", "fn_"))
                )
            )
        ):
            raise InputRejectedError("SQL_UNSAFE_FUNCTION", "禁止有副作用或外部访问的函数")
        if dialect == "tsql":
            # 四段式名称可跳出登记的 SQL Server 实例访问 linked server；
            # 锁提示即使出现在 SELECT 中也可能改变源端并发语义。
            if isinstance(node, exp.Table) and node.args.get("catalog"):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止跨 linked server 读取")
            # Any table hint can change locking/isolation or force a plan that
            # defeats the source-side read-only account. Reject all forms,
            # including SERIALIZABLE/PAGLOCK and the legacy ``table (XLOCK)``
            # syntax that sqlglot represents as an Anonymous table expression.
            if isinstance(node, exp.WithTableHint):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止 SQL Server 表提示")
            # APPLY evaluates an arbitrary table-valued expression for every
            # source row and can invoke filesystem/diagnostic functions that
            # are not represented as a normal Table node.
            if isinstance(node, exp.Lateral):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止 SQL Server APPLY 表值表达式")
            if isinstance(node, exp.Table) and not isinstance(node.this, exp.Identifier):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止 SQL Server 表值函数或提示语法")
            if isinstance(node, exp.Table):
                table_name = str(node.this.this).lower()
                if table_name in tsql_unsafe_objects:
                    raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止读取 SQL Server 系统对象")
                database = node.args.get("db")
                catalog = node.args.get("catalog")
                database_name = str(database.this).lower() if isinstance(database, exp.Identifier) else ""
                catalog_name = str(catalog.this).lower() if isinstance(catalog, exp.Identifier) else ""
                if database_name in {"sys", "information_schema"} or catalog_name in {
                    "master",
                    "model",
                    "msdb",
                    "tempdb",
                }:
                    raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止读取 SQL Server 系统对象")
            if isinstance(node, exp.QueryOption):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止 SQL Server OPTION 查询提示")
            if isinstance(node, exp.ForClause) and str(node.args.get("kind", "")).upper() == "BROWSE":
                raise InputRejectedError("SQL_NOT_READ_ONLY", "禁止 SQL Server FOR BROWSE")
            if isinstance(node, exp.Offset):
                raise InputRejectedError("SQL_RESULT_BUDGET_UNSUPPORTED", "SQL Server OFFSET/FETCH 不支持安全结果预算")
            limit = query.args.get("limit")
            options = limit.args.get("limit_options") if limit is not None else None
            if options is not None and (options.args.get("percent") or options.args.get("with_ties")):
                raise InputRejectedError("SQL_RESULT_BUDGET_UNSUPPORTED", "SQL Server TOP PERCENT/WITH TIES 无法应用结果预算")
            if limit is not None and isinstance(limit.args.get("expression"), exp.Placeholder):
                raise InputRejectedError("SQL_PARAMETER_MISMATCH", "SQL Server TOP 数量必须是固定整数")
            # Apply the same budget constraints to nested SELECT/CTE limits.
            if isinstance(node, exp.Limit):
                expression = node.args.get("expression")
                if (
                    not isinstance(expression, exp.Literal)
                    or expression.is_string
                    or not str(expression.this).isdigit()
                ):
                    raise InputRejectedError(
                        "SQL_RESULT_BUDGET_UNSUPPORTED",
                        "SQL Server TOP 数量必须是固定整数",
                    )
                nested_options = node.args.get("limit_options")
                if nested_options is not None and (
                    nested_options.args.get("percent") or nested_options.args.get("with_ties")
                ):
                    raise InputRejectedError(
                        "SQL_RESULT_BUDGET_UNSUPPORTED",
                        "SQL Server TOP PERCENT/WITH TIES 无法应用结果预算",
                    )
                if isinstance(node.args.get("expression"), exp.Placeholder):
                    raise InputRejectedError("SQL_PARAMETER_MISMATCH", "SQL Server TOP 数量必须是固定整数")
    if dialect == "clickhouse":
        for node in query.walk():
            if node.args.get("format") or node.args.get("settings"):
                raise InputRejectedError("SQL_NOT_READ_ONLY", "ClickHouse查询不允许自定义FORMAT或SETTINGS")
            if isinstance(node, exp.Table) and not isinstance(node.this, exp.Identifier):
                raise InputRejectedError("SQL_UNSAFE_FUNCTION", "ClickHouse取数不支持外部表函数")
            if isinstance(node, exp.Placeholder) and (
                not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", node.name)
                or not isinstance(node.args.get("kind"), exp.DataType)
                or node.args["kind"].sql(dialect="clickhouse").lower() == "identifier"
            ):
                raise InputRejectedError("SQL_PARAMETER_MISMATCH", "ClickHouse参数请使用{name:Type}值占位符")
    return query


class SQLFailurePolicy:
    """只按明确驱动码或PostgreSQL SQLSTATE识别错误；未知错误不擅自重试。"""

    RETRYABLE_CODES = frozenset({1040, 1041, 1205, 1213, 2006, 2013})
    REJECTED_CODES = frozenset({1044, 1045, 1046, 1049, 1054, 1064, 1142, 1143, 1146, 1227})

    @classmethod
    def classify(cls, error: SQLAlchemyError) -> str:
        """公开只返回脱敏领域码，绝不透传包含 SQL/参数/秘密的驱动消息。"""
        sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
        # pyodbc 将 SQLSTATE 放在 args 的首个字符串中，不能依赖驱动对象
        # 提供 sqlstate 属性。只接受固定五位码，不根据错误正文猜测可重试性。
        if not isinstance(sqlstate, str) and isinstance(error, DBAPIError) and error.orig is not None:
            sqlstate = next(
                (
                    item
                    for item in error.orig.args
                    if isinstance(item, str) and re.fullmatch(r"[0-9A-Z]{5}", item)
                ),
                None,
            )
        if isinstance(sqlstate, str):
            if sqlstate.startswith(("08", "40", "53")) or sqlstate in {
                "HYT00",
                "HYT01",
                "S1T00",
                "S1T01",
                "57P01",
                "57P02",
                "57P03",
            }:
                return "SOURCE_UNAVAILABLE"
            if sqlstate.startswith(("22", "23", "24", "25", "27", "28", "3D", "42", "43", "S0")):
                return "SQL_SOURCE_REJECTED"
        arguments = (
            error.orig.args if isinstance(error, DBAPIError) and error.orig is not None else ()
        )
        code = arguments[0] if arguments and isinstance(arguments[0], int) else None
        if code in cls.RETRYABLE_CODES:
            return "SOURCE_UNAVAILABLE"
        if code in cls.REJECTED_CODES:
            return "SQL_SOURCE_REJECTED"
        return "SQL_SOURCE_ERROR"


@lru_cache(maxsize=512)
def _bounded_query(source: str, dialect: str, max_rows: int) -> str:
    """按原文、方言与返回上限复用不可变 SQL，绑定值与权限逐次校验。"""
    query = validate_read_query(source, dialect=dialect)
    # 外包 LIMIT 同样限制 UNION，保留原查询自身更小的 LIMIT 和排序。
    rendered = query.sql(dialect=PostgreSQLReadDialect if dialect == "postgres" else dialect)
    if dialect == "tsql":
        # SQL Server 没有 LIMIT。把 TOP 写回 AST，避免将 ORDER BY 放进
        # 不允许排序的派生表；已有较小 TOP 时保留其原有结果上限。
        bounded_rows = max_rows + 1
        current_limit = query.args.get("limit")
        current_expression = current_limit.expression if current_limit is not None else None
        if isinstance(current_expression, exp.Literal) and not current_expression.is_string:
            try:
                bounded_rows = min(bounded_rows, int(current_expression.this))
            except (TypeError, ValueError):
                pass
        bounded_query = query.copy()
        if bounded_query.args.get("limit") is not None:
            # TSQL parser stores TOP as Limit. Replacing its expression avoids
            # sqlglot emitting the unsupported ``TOP ... LIMIT ...`` pair.
            bounded_query.args["limit"].set("expression", exp.Literal.number(bounded_rows))
        else:
            bounded_query = bounded_query.limit(bounded_rows)
        sql = bounded_query.sql(dialect="tsql")
    else:
        sql = f"SELECT * FROM ({rendered}) AS _bounded_query LIMIT {max_rows + 1}"
    return sql


class SQLConnector:
    """使用短连接租约、流式有界读取及取消时失效连接，避免协议污染。"""

    def __init__(self, pools: PoolRegistry) -> None:
        self._pools = pools

    async def execute(
        self,
        connection: ConnectionSnapshot,
        request: SqlExecutionRequest,
        context: ExecutionContext,
    ) -> SqlDriverResult:
        """账号权限执行入口；旧 query/fetch 的只读协议不在此复用。"""
        if connection.kind not in {"sql", "doris"}:
            raise DomainError("DATABASE_EXECUTION_UNSUPPORTED", "当前数据库仅支持只读取数，不提供账号写执行", 409)
        return await SqlAccountExecutor(self._pools).execute(connection, request, context)

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        """规则操作参数转为同一受控 SQL 查询契约。"""
        operation = request.operation
        return await self.query(
            request.connection,
            QueryRequest(
                sql=operation.query or "",
                parameters=request.parameters,
                max_rows=operation.max_rows,
                max_bytes=operation.max_bytes,
                timeout_seconds=operation.timeout_seconds,
            ),
            context,
        )

    async def query(
        self, connection: ConnectionSnapshot, request: QueryRequest, context: ExecutionContext
    ) -> ConnectorResult:
        """返回 rows/columns；截断保留标记，不把驱动错误或 SQL 参数写入公开错误。"""
        dialect = {
            "postgresql": "postgres",
            "sqlserver": "tsql",
        }.get(connection.kind, "mysql")
        sql = _bounded_query(request.sql, dialect, request.max_rows)
        statement = SqlAccountExecutor.statement(sql)
        expected = set(statement.compile().params)
        if expected != set(request.parameters):
            raise InputRejectedError("SQL_PARAMETER_MISMATCH", "SQL 参数必须与绑定占位符一致")
        try:
            async with asyncio.timeout(bounded_timeout(context, request.timeout_seconds)):
                async with self._pools.lease(connection, context) as resource:
                    if resource.engine is None:
                        raise DomainError("CONNECTOR_KIND_MISMATCH", "SQL 连接器需要数据库池")
                    async with resource.engine.connect() as handle:
                        try:
                            async with handle.stream(statement, request.parameters) as cursor:
                                columns = list(cursor.keys())
                                rows: list[JsonObject] = []
                                size = len(
                                    canonical_json({"rows": [], "columns": columns}).encode()
                                )
                                truncated = False
                                async for row in cursor.mappings():
                                    if len(rows) >= request.max_rows:
                                        truncated = True
                                        break
                                    item: JsonObject = {
                                        str(key): json_scalar(value) for key, value in row.items()
                                    }
                                    size += len(canonical_json(item).encode()) + 1
                                    if size > request.max_bytes:
                                        truncated = True
                                        break
                                    rows.append(item)
                                return ConnectorResult(
                                    value={"rows": list(rows), "columns": columns},
                                    truncated=truncated,
                                    columns=tuple(
                                        ColumnMetadata(name=column) for column in columns
                                    ),
                                )
                        except (asyncio.CancelledError, SQLAlchemyError):
                            # 未完全消费/被取消后，不将可能失步的连接交给下一个查询。
                            await handle.invalidate()
                            raise
        except TimeoutError as error:
            raise DomainError("QUERY_TIMEOUT", "数据查询超时", 504) from error
        except SQLAlchemyError as error:
            code = SQLFailurePolicy.classify(error)
            if code == "SQL_SOURCE_REJECTED":
                raise ToolFeedbackError(code, "只读查询被源端明确拒绝，请核对语法、对象及账号权限", 400) from error
            raise DomainError(
                code,
                "数据库查询失败，请检查来源状态和操作配置",
                503 if code == "SOURCE_UNAVAILABLE" else 400,
            ) from error


@dataclass(frozen=True, kw_only=True)
class TableListRequest:
    """元数据分页请求，授权数据库由上层校验后传入。"""

    database: str
    offset: int = 0
    limit: int = 100


@dataclass(frozen=True, kw_only=True)
class TableDescriptionRequest:
    """元数据表标识采用值参数，禁止拼接为 SQL 标识符。"""

    database: str
    table: str


class DorisConnector(SQLConnector):
    """Doris 查询与账号执行通过 MySQL 协议适配，事务语义保持源端 AUTOCOMMIT。"""

    async def list_tables(
        self, connection: ConnectionSnapshot, request: TableListRequest, context: ExecutionContext
    ) -> ConnectorResult:
        """使用 information_schema 分页；上层必须继续按 Profile 表范围过滤。"""
        if request.offset < 0 or not 1 <= request.limit <= 1000:
            raise DomainError("INVALID_PAGE", "元数据分页超出范围")
        return await self.query(
            connection,
            QueryRequest(
                sql="SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type FROM information_schema.tables WHERE TABLE_SCHEMA = :database ORDER BY TABLE_NAME LIMIT :limit OFFSET :offset",
                parameters={
                    "database": request.database,
                    "limit": request.limit,
                    "offset": request.offset,
                },
                max_rows=request.limit,
            ),
            context,
        )

    async def describe_table(
        self,
        connection: ConnectionSnapshot,
        request: TableDescriptionRequest,
        context: ExecutionContext,
    ) -> ConnectorResult:
        """返回有序列元数据；上层按列授权投影后才能暴露给模型。"""
        return await self.query(
            connection,
            QueryRequest(
                sql="SELECT COLUMN_NAME AS column_name, DATA_TYPE AS data_type, IS_NULLABLE AS is_nullable, COLUMN_COMMENT AS comment FROM information_schema.columns WHERE TABLE_SCHEMA = :database AND TABLE_NAME = :table ORDER BY ORDINAL_POSITION",
                parameters={"database": request.database, "table": request.table},
            ),
            context,
        )
