"""保守的 Doris SELECT 子集：AST、作用域及列授权在执行前同时验证。"""

from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from agent_platform.adapters.connectors.sql import validate_read_query
from agent_platform.shared.contracts import DomainError, InputRejectedError


class DorisSQLPolicy:
    """默认拒绝未知函数、跨 catalog 和不能解析的列，不靠模型声明安全。"""

    FUNCTIONS = frozenset(
        {
            "COUNT",
            "SUM",
            "AVG",
            "MIN",
            "MAX",
            "COALESCE",
            "IF",
            "IFNULL",
            "NULLIF",
            "ABS",
            "ROUND",
            "FLOOR",
            "CEIL",
            "CAST",
            "TRY_CAST",
            "UPPER",
            "LOWER",
            "LENGTH",
            "CHAR_LENGTH",
            "CONCAT",
            "SUBSTRING",
            "TRIM",
            "EXTRACT",
            "DATE",
            "YEAR",
            "MONTH",
            "DAY",
            "CASE",
            "ROW_NUMBER",
            "RANK",
            "DENSE_RANK",
        }
    )

    def validate(self, sql: str, database: str, columns: dict[str, list[str]]) -> str:
        """返回已经展开通配并限定库表列的 SQL；值占位符保持独立绑定。"""
        try:
            query = validate_read_query(sql)
            for node in query.walk():
                if isinstance(node, (exp.Hint, exp.Anonymous, exp.Parameter, exp.SessionParameter)):
                    self._reject()
                if isinstance(node, exp.Func) and node.sql_name() not in self.FUNCTIONS:
                    self._reject()
            for scope in traverse_scope(query):
                for source in scope.sources.values():
                    if isinstance(source, Scope):
                        continue
                    if (
                        not isinstance(source, exp.Table)
                        or not isinstance(source.this, exp.Identifier)
                        or source.catalog
                        or (source.db and source.db != database)
                        or source.name not in columns
                    ):
                        self._deny()
            schema: dict[str, object] = {
                database: {
                    table: dict.fromkeys(names, "UNKNOWN") for table, names in columns.items()
                }
            }
            qualified = qualify(
                query,
                dialect="mysql",
                db=database,
                schema=schema,
                validate_qualify_columns=True,
                identify=True,
                quote_identifiers=True,
            )
            for scope in traverse_scope(qualified):
                for column in scope.columns:
                    column_source = scope.sources.get(column.table)
                    if isinstance(column_source, exp.Table) and column.name not in columns.get(
                        column_source.name, []
                    ):
                        self._deny()
                    if column_source is None:
                        self._deny()
            return qualified.sql(dialect="mysql")
        except OptimizeError as error:
            raise DomainError("DORIS_ACCESS_DENIED", "查询包含无法授权的表或列", 403) from error
        except DomainError as error:
            if error.code.startswith("DORIS_"):
                raise
            raise InputRejectedError("DORIS_QUERY_REJECTED", "仅允许可完整验证的单条只读查询") from error

    @staticmethod
    def _reject() -> None:
        raise InputRejectedError("DORIS_QUERY_REJECTED", "查询包含未批准的语法或函数")

    @staticmethod
    def _deny() -> None:
        raise DomainError("DORIS_ACCESS_DENIED", "查询包含未授权的数据资源", 403)
