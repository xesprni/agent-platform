"""外部 MySQL 协议执行适配：不解析权限、不改写 SQL，流式读取并明确提交。"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field, replace
from typing import Final, Protocol, runtime_checkable

import asyncmy
from asyncmy.cursors import SSCursor
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.elements import TextClause

from agent_platform.adapters.connectors.base import bounded_timeout, json_scalar
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    ExecutionColumn,
    ExecutionLimits,
    ExecutionResultKind,
    RowcountSemantics,
)
from agent_platform.modules.policies.compiler import canonical_json
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import DomainError, ExecutionContext


@dataclass(frozen=True, kw_only=True)
class SqlExecutionRequest:
    """固定 SQL 与返回预算；max_rows/max_bytes 只裁剪结果，不修改命令。"""

    sql: str
    parameters: JsonObject = field(default_factory=dict)
    max_rows: int = ExecutionLimits.DEFAULT_MAX_ROWS
    max_bytes: int = ExecutionLimits.MAX_BYTES
    timeout_seconds: float = ExecutionLimits.TIMEOUT_MS / 1000


@dataclass(frozen=True, kw_only=True)
class SqlDriverResult:
    """驱动确认的本次事实，-1 rowcount 必须映射为 None。"""

    result_kind: ExecutionResultKind
    columns: tuple[ExecutionColumn, ...] = ()
    rows: tuple[JsonObject, ...] = ()
    truncated: bool = False
    affected_rows: int | None = None
    rowcount_semantics: RowcountSemantics = RowcountSemantics.UNKNOWN
    completion_state: CompletionState = CompletionState.COMPLETED
    credential_generation: str | None = None


@runtime_checkable
class ExecutableConnector(Protocol):
    """新增执行能力不要求 HTTP 或旧 fetch 实现执行命令。"""

    async def execute(
        self,
        connection: ConnectionSnapshot,
        request: SqlExecutionRequest,
        context: ExecutionContext,
    ) -> SqlDriverResult: ...


class SqlExecutionFailure(DomainError):
    """脱敏源端错误；unknown 表示发送或提交可能已经发生，不能自动重试。"""

    def __init__(
        self,
        code: str,
        *,
        unknown: bool,
        source_code: int | None = None,
        rejection: DomainError | None = None,
    ) -> None:
        self.unknown = unknown
        self.source_code = source_code
        if rejection is not None:
            super().__init__(code, rejection.message, rejection.status_code)
        elif unknown:
            super().__init__(
                code, "数据库执行结果未知；先核验执行回执和源端状态，禁止自动重发同一命令", 409
            )
        elif code in {"DATABASE_TIMEOUT", "DATABASE_UNAVAILABLE"}:
            super().__init__(code, "用户 SQL 尚未发送，建立数据库连接或准备命令失败", 503)
        else:
            super().__init__(code, "数据库账号拒绝或语句执行失败，请检查账号权限和语句")


class CancelledBeforeSqlDispatch(Exception):
    """标注标准取消异常的原因，供回执用例识别本次业务 SQL 尚未发送。"""


@dataclass(frozen=True, kw_only=True)
class PreparedSqlCommand:
    """已在本地完成驱动校验和参数绑定；创建本对象的过程不发送用户 SQL。"""

    driver: asyncmy.Connection
    cursor: SSCursor
    statement: str
    parameters: tuple[object, ...]


class SqlAccountExecutor:
    """复用注册表租约；不跨调用保留事务、默认库、变量或临时表。"""

    PERMISSION_CODES: Final = frozenset({1044, 1045, 1142, 1143, 1227, 1370})
    REJECTION_CODES: Final = frozenset(
        {1046, 1049, 1050, 1051, 1054, 1060, 1061, 1062, 1064, 1091, 1146}
    )
    DORIS_GENERIC_ERROR_CODE: Final = 1105
    DORIS_SYNCHRONOUS_COMMAND: Final = re.compile(
        r"^(?:INSERT|UPDATE|DELETE|SET|USE|GRANT|REVOKE|(?:CREATE|DROP|TRUNCATE)\s+(?:TABLE|DATABASE|VIEW))\b",
        re.I,
    )
    LITERAL_OR_COMMENT: Final = re.compile(
        r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"|`(?:``|[^`])*`|/\*.*?\*/|--[ \t][^\n]*|\#[^\n]*",
        re.S,
    )
    LITERAL_BIND: Final = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")

    @classmethod
    def statement(cls, sql: str) -> TextClause:
        """命名值参数仅位于 SQL 正文；字符串/注释中的 :name 必须原样发给源端。

        SQLAlchemy text 不区分字面量和命名绑定。这里仅转义其绑定标记，编译时
        会还原原字符；不解析 AST、不替换 SQL 字面值、不改写源端命令语义。
        """
        escaped = cls.LITERAL_OR_COMMENT.sub(
            lambda match: cls.LITERAL_BIND.sub(r"\\:\1", match.group()), sql
        )
        return text(escaped)

    @staticmethod
    def _leading_sql(sql: str) -> str:
        """只供生命周期与完成状态说明使用；不解析或限制账号 SQL 权限。"""
        return re.sub(r"\A(?:\s|/\*.*?\*/|--[^\n]*(?:\n|$)|\#[^\n]*(?:\n|$))*", "", sql, flags=re.S)

    @classmethod
    def _permission_denied(cls, kind: str, code: int | None, message: object) -> bool:
        """Doris 4.1 将 CREATE/LOAD 权限拒绝包在通用1105，不能将其余1105误判。"""
        if code in cls.PERMISSION_CODES:
            return True
        return bool(
            kind == "doris"
            and code == cls.DORIS_GENERIC_ERROR_CODE
            and isinstance(message, str)
            and re.match(
                r"^errCode\s*=\s*\d+,\s*detailMessage\s*=\s*(?:Access denied(?:[;:]|\s+for\b)|[A-Z_]+ command denied to user\b)",
                message,
                re.I,
            )
        )

    def __init__(self, pools: PoolRegistry) -> None:
        self.pools = pools

    @staticmethod
    def validate(request: SqlExecutionRequest) -> None:
        """仅校验协议/预算/绑定；未知 AST 和复合 DDL 不作为权限门禁。"""
        if (
            not request.sql.strip()
            or type(request.max_rows) is not int
            or not 1 <= request.max_rows <= ExecutionLimits.MAX_SAFE_INTEGER
            or not 1 <= request.max_bytes <= ExecutionLimits.ADAPTER_MAX_BYTES
            or not 0 < request.timeout_seconds <= ExecutionLimits.ADAPTER_TIMEOUT_SECONDS
        ):
            raise DomainError("DATABASE_INVALID_ARGUMENT", "执行输入或预算超出范围")
        if set(SqlAccountExecutor.statement(request.sql).compile().params) != set(
            request.parameters
        ):
            raise DomainError("SQL_PARAMETER_MISMATCH", "SQL 参数必须与绑定占位符一致")
        # 此入口每次只有一个提交边界，显式跨调用事务没有可恢复的会话身份。
        leading = SqlAccountExecutor._leading_sql(request.sql).upper()
        if re.match(
            r"(?:BEGIN|START\s+TRANSACTION|COMMIT|ROLLBACK|SAVEPOINT|RELEASE\s+SAVEPOINT|XA)\b",
            leading,
        ):
            raise DomainError(
                "DATABASE_TRANSACTION_UNSUPPORTED", "不支持跨调用事务；每次执行独立提交"
            )

    async def execute(
        self,
        connection: ConnectionSnapshot,
        request: SqlExecutionRequest,
        context: ExecutionContext,
    ) -> SqlDriverResult:
        """发送后超时/断线/提交确认丢失返回未知；取消不意味着源端回滚。"""
        self.validate(request)
        dispatched = False
        try:
            async with asyncio.timeout(bounded_timeout(context, request.timeout_seconds)):
                async with self.pools.lease(connection, context) as resource:
                    if resource.engine is None:
                        raise DomainError("CONNECTOR_KIND_MISMATCH", "执行入口需要 SQL/Doris 连接")
                    async with resource.engine.connect() as handle:
                        try:
                            if connection.kind != "doris":
                                # 新执行每条语句独立提交，避免 COMMIT 为排空只读结果继续拉取尾部。
                                await handle.execution_options(isolation_level="AUTOCOMMIT")
                            prepared = await self._prepare(handle, request)
                            dispatched = True
                            result = await self._run(prepared, request, connection.kind)
                            return replace(
                                result, credential_generation=resource.credential_generation
                            )
                        finally:
                            # 仅丢本租约物理连接；不 dispose 整池。提交在 _run 内确认后才归还。
                            await handle.invalidate()
        except asyncio.CancelledError as error:
            if not dispatched:
                # 保留标准取消异常，外层 asyncio.timeout 仍能按原截止时间转换它。
                raise error from CancelledBeforeSqlDispatch()
            raise
        except SqlExecutionFailure:
            raise
        except DomainError as error:
            if dispatched:
                raise SqlExecutionFailure("DATABASE_OUTCOME_UNKNOWN", unknown=True) from error
            raise SqlExecutionFailure(error.code, unknown=False, rejection=error) from error
        except TimeoutError as error:
            raise SqlExecutionFailure(
                "DATABASE_OUTCOME_UNKNOWN" if dispatched else "DATABASE_TIMEOUT", unknown=dispatched
            ) from error
        except (SQLAlchemyError, asyncmy.errors.Error) as error:
            code, message = self._driver_error(error)
            if not dispatched and self._permission_denied(connection.kind, code, message):
                raise SqlExecutionFailure(
                    "DATABASE_SOURCE_PERMISSION_DENIED", unknown=False, source_code=code
                ) from error
            # 派发后的连接失效或上下文退出即使带有权限错误码，也不能证明先前语句未执行。
            raise SqlExecutionFailure(
                "DATABASE_OUTCOME_UNKNOWN" if dispatched else "DATABASE_UNAVAILABLE",
                unknown=dispatched,
                source_code=code,
            ) from error
        except Exception as error:
            # 未识别的驱动/工厂异常同样遵循真实派发边界，公开信息不带原异常。
            raise SqlExecutionFailure(
                "DATABASE_OUTCOME_UNKNOWN" if dispatched else "DATABASE_UNAVAILABLE",
                unknown=dispatched,
            ) from error

    @staticmethod
    def _driver_error(error: Exception) -> tuple[int | None, object]:
        """提取首个数值驱动码及供内部匹配的说明；原文不进入回执。"""
        if isinstance(error, DBAPIError) and error.orig is not None:
            args = error.orig.args
        elif isinstance(error, asyncmy.errors.Error):
            args = error.args
        else:
            args = ()
        code = args[0] if args and isinstance(args[0], int) else None
        return code, args[1] if len(args) > 1 else None

    @staticmethod
    async def _prepare(handle: AsyncConnection, request: SqlExecutionRequest) -> PreparedSqlCommand:
        """取得流式游标并编译命名参数；任何失败均先于命令派发。"""
        raw = await handle.get_raw_connection()
        driver = raw.driver_connection
        if not isinstance(driver, asyncmy.Connection):
            raise DomainError("CONNECTOR_KIND_MISMATCH", "账号执行需要锁版 MySQL 协议驱动")
        cursor = driver.cursor(SSCursor)
        if not isinstance(cursor, SSCursor):
            raise DomainError("CONNECTOR_KIND_MISMATCH", "账号执行需要流式驱动游标")
        compiled = SqlAccountExecutor.statement(request.sql).compile(dialect=handle.dialect)
        # 锁版 mysql+asyncmy 使用位置占位符；值交给驱动绑定，不插入编译后 SQL。
        parameters = tuple(request.parameters[name] for name in (compiled.positiontup or ()))
        return PreparedSqlCommand(
            driver=driver, cursor=cursor, statement=compiled.string, parameters=parameters
        )

    @staticmethod
    async def _run(
        prepared: PreparedSqlCommand, request: SqlExecutionRequest, kind: str
    ) -> SqlDriverResult:
        """发送命令并确认协议尾部。仅保留首集，后续错误不能证明先前没有副作用。"""
        cursor = prepared.cursor
        try:
            await cursor.execute(prepared.statement, prepared.parameters)
        except asyncmy.errors.Error as error:
            code, message = SqlAccountExecutor._driver_error(error)
            # 存储过程可先产生副作用再返回首个错误包；不能用错误码推断整次调用没有执行。
            if not re.match(r"CALL\b", SqlAccountExecutor._leading_sql(request.sql), re.I):
                if SqlAccountExecutor._permission_denied(kind, code, message):
                    raise SqlExecutionFailure(
                        "DATABASE_SOURCE_PERMISSION_DENIED", unknown=False, source_code=code
                    ) from error
                if code in SqlAccountExecutor.REJECTION_CODES:
                    raise SqlExecutionFailure(
                        "DATABASE_SOURCE_REJECTED", unknown=False, source_code=code
                    ) from error
            raise SqlExecutionFailure(
                "DATABASE_OUTCOME_UNKNOWN", unknown=True, source_code=code
            ) from error
        columns = tuple(ExecutionColumn(name=str(item[0])) for item in (cursor.description or ()))
        if len({column.name for column in columns}) != len(columns):
            # JSON 对象无法表达重复列名，不能覆盖一列后冒充完整证据。
            raise DomainError("UNSUPPORTED_DATA_TYPE", "结果列名重复，请为查询列指定唯一别名")
        result_kind = (
            ExecutionResultKind.ROWS
            if cursor.description is not None
            else ExecutionResultKind.COMMAND
        )
        rows: list[JsonObject] = []
        size = len(
            canonical_json(
                {"columns": [column.model_dump() for column in columns], "rows": []}
            ).encode()
        )
        truncated = size > request.max_bytes
        if truncated:
            columns = ()
        count = (
            cursor.rowcount if isinstance(cursor.rowcount, int) and cursor.rowcount >= 0 else None
        )
        try:
            if result_kind == ExecutionResultKind.ROWS and not truncated:
                while (row := await cursor.fetchone()) is not None:
                    if len(rows) >= request.max_rows:
                        truncated = True
                        break
                    item = {
                        column.name: json_scalar(value)
                        for column, value in zip(columns, row, strict=True)
                    }
                    size += len(canonical_json(item).encode()) + 1
                    if size > request.max_bytes:
                        truncated = True
                        break
                    rows.append(item)
            if not truncated:
                # nextset 读取下一个响应头：可能是结果集，也可能是首集后才到达的错误。
                truncated = bool(await cursor.nextset())
            if kind != "doris" and result_kind == ExecutionResultKind.COMMAND and not truncated:
                # 原生游标不建立 SQLAlchemy autobegin；直接确认源端后置 commit。
                await prepared.driver.commit()
        except asyncmy.errors.Error as error:
            # 首集已经返回或命令已经受理，后续错误不能证明之前没有副作用。
            code = error.args[0] if error.args and isinstance(error.args[0], int) else None
            raise SqlExecutionFailure(
                "DATABASE_OUTCOME_UNKNOWN", unknown=True, source_code=code
            ) from None
        completion = CompletionState.COMPLETED
        if truncated:
            completion = CompletionState.ACCEPTED
        if (
            kind == "doris"
            and result_kind == ExecutionResultKind.COMMAND
            and not SqlAccountExecutor.DORIS_SYNCHRONOUS_COMMAND.match(
                SqlAccountExecutor._leading_sql(request.sql)
            )
        ):
            # 已知同步命令外保守只报告受理，包括未来方言异步 DDL；此分类不拒绝 SQL。
            completion = CompletionState.ACCEPTED
        return SqlDriverResult(
            result_kind=result_kind,
            columns=columns,
            rows=tuple(rows),
            truncated=truncated,
            affected_rows=count
            if count is not None and result_kind == ExecutionResultKind.COMMAND
            else None,
            rowcount_semantics=RowcountSemantics.MATCHED
            if count is not None
            and result_kind == ExecutionResultKind.COMMAND
            and kind == "sql"
            and re.match(r"UPDATE\b", SqlAccountExecutor._leading_sql(request.sql), re.I)
            else RowcountSemantics.DRIVER_REPORTED
            if count is not None and result_kind == ExecutionResultKind.COMMAND
            else RowcountSemantics.UNKNOWN,
            completion_state=completion,
        )
