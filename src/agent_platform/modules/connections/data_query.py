"""统一 Doris 工具用例：授权、受限执行和先持久化后返回的证据链。"""

import hashlib
import hmac
import time
from datetime import UTC, datetime
from typing import Protocol

from agent_platform.adapters.connectors.base import ConnectorResult, QueryRequest
from agent_platform.adapters.connectors.sql import TableDescriptionRequest
from agent_platform.modules.connections.doris_schemas import (
    DescribeDorisTableQuery,
    DorisAccess,
    DorisLimits,
    DorisQueryCommand,
    DorisToolContext,
    ListDorisTablesQuery,
)
from agent_platform.modules.connections.doris_sql import DorisSQLPolicy
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import (
    DomainError,
    ExecutionContext,
    InputRejectedError,
    SnapshotStore,
    ToolFeedbackError,
)
from agent_platform.shared.json import digest
from agent_platform.shared.schemas import (
    JSON_OBJECT_ADAPTER,
    JSON_OBJECT_LIST_ADAPTER,
    STRING_LIST_ADAPTER,
)


class DorisAuthorization(Protocol):
    """数据库授权适配器可替换，生产必须每次读取实时权限。"""

    async def authorize(
        self, connection_id: str, database_name: str, context: DorisToolContext
    ) -> DorisAccess: ...


class DorisDataConnector(Protocol):
    """只暴露工具所需的查询和表结构能力，生产由 DorisConnector 实现。"""

    async def query(
        self, connection: ConnectionSnapshot, request: QueryRequest, context: ExecutionContext
    ) -> ConnectorResult: ...

    async def describe_table(
        self,
        connection: ConnectionSnapshot,
        request: TableDescriptionRequest,
        context: ExecutionContext,
    ) -> ConnectorResult: ...


class DataQueryService:
    """不接受连接串；外部读取和证据写入受同一个运行 deadline/fencing 约束。"""

    def __init__(
        self,
        authorizer: DorisAuthorization,
        connector: DorisDataConnector,
        snapshots: SnapshotStore,
        cursor_secret: str,
    ) -> None:
        self.authorizer = authorizer
        self.connector = connector
        self.snapshots = snapshots
        self.cursor_secret = cursor_secret.encode()
        self.sql_policy = DorisSQLPolicy()

    async def list_tables(
        self, query: ListDorisTablesQuery, context: DorisToolContext
    ) -> JsonObject:
        """对授权表集合分页；不会先拉取全库元数据再向模型泄露名称。"""
        access = await self.authorizer.authorize(query.connection_id, query.database, context)
        request_digest, key, previous = await self._previous(
            {**query.model_dump(mode="json"), "access_digest": digest(access.columns)},
            context,
            "list",
        )
        if previous is not None:
            return previous
        names = sorted(access.columns)
        scope = digest(
            {
                "tenant": context.execution.tenant_id,
                "connection": query.connection_id,
                "revision": access.connection.revision,
                "database": query.database,
                "columns": access.columns,
            }
        )
        offset = self._offset(query.cursor, scope)
        selected = names[offset : offset + query.page_size]
        rows: list[JsonObject] = []
        # 仅查询当前页授权名称。显式 IN 绑定避免跨库信息枚举，返回数仍有硬上限。
        if selected:
            bindings: JsonObject = {"database": query.database}
            placeholders: list[str] = []
            for index, name in enumerate(selected):
                bindings[f"table_{index}"] = name
                placeholders.append(f":table_{index}")
            result = await self.connector.query(
                access.connection,
                QueryRequest(
                    sql="SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type FROM information_schema.tables "
                    f"WHERE TABLE_SCHEMA=:database AND TABLE_NAME IN ({','.join(placeholders)}) ORDER BY TABLE_NAME",
                    parameters=bindings,
                    max_rows=query.page_size,
                    timeout_seconds=access.binding.timeout_ms / 1000,
                ),
                context.execution,
            )
            rows = self._rows(result.value)
        next_offset = offset + query.page_size
        response = JSON_OBJECT_ADAPTER.validate_python(
            {
                "items": rows,
                "next_cursor": self._cursor(next_offset, scope)
                if next_offset < len(names)
                else None,
                "connection_revision": access.connection.revision,
            }
        )
        await self._revalidate(access, context)
        return await self._save(key, request_digest, response)

    async def describe_table(
        self, query: DescribeDorisTableQuery, context: DorisToolContext
    ) -> JsonObject:
        """源表注释仅作为外部数据返回；不赋予系统指令语义。"""
        access = await self.authorizer.authorize(query.connection_id, query.database, context)
        if query.table not in access.columns:
            raise DomainError("DORIS_ACCESS_DENIED", "Doris 资源未授权", 403)
        request_digest, key, previous = await self._previous(
            {**query.model_dump(mode="json"), "access_digest": digest(access.columns)},
            context,
            "describe",
        )
        if previous is not None:
            return previous
        result = await self.connector.describe_table(
            access.connection,
            TableDescriptionRequest(database=query.database, table=query.table),
            context.execution,
        )
        columns = [
            row
            for row in self._rows(result.value)
            if row.get("column_name") in access.columns[query.table]
        ]
        response = JSON_OBJECT_ADAPTER.validate_python(
            {
                "table": query.table,
                "columns": columns,
                "truncated": result.truncated,
                "connection_revision": access.connection.revision,
            }
        )
        await self._revalidate(access, context)
        return await self._save(key, request_digest, response)

    async def query(self, command: DorisQueryCommand, context: DorisToolContext) -> JsonObject:
        """恢复复用已保存证据；相同调用 ID 不允许换输入。错误不伪装为空行。"""
        started = time.monotonic()
        access = await self.authorizer.authorize(command.connection_id, command.database, context)
        sql = self.sql_policy.validate(command.sql, command.database, access.columns)
        request_digest, key, previous = await self._previous(
            {**command.model_dump(mode="json"), "access_digest": digest(access.columns)},
            context,
            "query",
        )
        if previous is not None:
            return previous
        try:
            result = await self.connector.query(
                access.connection,
                QueryRequest(
                    sql=sql,
                    parameters=command.parameters,
                    max_rows=min(command.max_rows, access.binding.max_rows),
                    max_bytes=DorisLimits.MAX_BYTES,
                    timeout_seconds=min(command.timeout_ms, access.binding.timeout_ms) / 1000,
                ),
                context.execution,
            )
        except InputRejectedError as error:
            # 仅明确的源端派发前参数拒绝保留可纠正类型，网络/结果未知不在此分支。
            code = "DORIS_INVALID_ARGUMENT" if error.code == "SQL_PARAMETER_MISMATCH" else error.code
            raise InputRejectedError(code, error.message, error.status_code) from error
        except ToolFeedbackError as error:
            # 只有连接器明确标记的只读源端拒绝可继续；网络未知仍走原失败分支。
            await self._revalidate(access, context)
            raise ToolFeedbackError("DORIS_QUERY_FAILED", "只读查询被源端明确拒绝，请核对语句及账号权限", error.status_code) from error
        except DomainError as error:
            code = {
                "QUERY_TIMEOUT": "DORIS_QUERY_TIMEOUT",
                "DEADLINE_EXCEEDED": "DORIS_QUERY_TIMEOUT",
                "SQL_PARAMETER_MISMATCH": "DORIS_INVALID_ARGUMENT",
                "POOL_BUDGET_EXCEEDED": "DORIS_RESOURCE_EXHAUSTED",
            }.get(error.code, "DORIS_QUERY_FAILED")
            raise DomainError(
                code, "Doris 查询未成功，请根据错误码检查授权、预算或数据源", error.status_code
            ) from error
        rows = self._rows(result.value)
        response = JSON_OBJECT_ADAPTER.validate_python(
            {
                "query_id": f"{context.execution.run_id}:{context.tool_call_id}",
                "source_query_id": None,
                "status": "SUCCEEDED",
                "columns": [{"name": column.name, "type": column.type} for column in result.columns]
                or [
                    {"name": name, "type": "unknown"}
                    for name in STRING_LIST_ADAPTER.validate_python(
                        result.value.get("columns", [])
                    )
                ],
                "rows": rows,
                "returned_rows": len(rows),
                "truncated": result.truncated,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "captured_at": datetime.now(UTC).isoformat(),
                "connection_revision": access.connection.revision,
                "evidence_ref": key,
                "error_code": None,
            }
        )
        # 再授权防止长查询期间撤权；SnapshotStore 在提交时验证 attempt 和运行状态。
        await self._revalidate(access, context)
        return await self._save(key, request_digest, response)

    async def _revalidate(self, initial: DorisAccess, context: DorisToolContext) -> None:
        """查询期间的列撤权也必须阻止原结果返回；仅检查账号仍有效并不足够。"""
        current = await self.authorizer.authorize(
            initial.binding.connection_id, initial.binding.database, context
        )
        if (
            current.connection != initial.connection
            or current.binding != initial.binding
            or current.columns != initial.columns
        ):
            raise DomainError(
                "DORIS_ACCESS_DENIED", "查询期间授权范围发生变化，请重新发起查询", 403
            )

    async def _previous(
        self, payload: JsonObject, context: DorisToolContext, operation: str
    ) -> tuple[str, str, JsonObject | None]:
        request_digest = digest({"operation": operation, "payload": payload})
        key = f"doris:{hashlib.sha256(context.tool_call_id.encode()).hexdigest()}"
        previous = await self.snapshots.get(key)
        if previous:
            if previous.get("input_digest") != request_digest:
                raise DomainError("TOOL_CALL_CONFLICT", "同一工具调用不能修改输入", 409)
            return request_digest, key, previous["result"]
        return request_digest, key, None

    async def _save(self, key: str, request_digest: str, result: JsonObject) -> JsonObject:
        await self.snapshots.put(key, {"input_digest": request_digest, "result": result})
        return result

    def _cursor(self, offset: int, scope: str) -> str:
        value = f"{scope}:{offset}"
        signature = hmac.new(self.cursor_secret, value.encode(), hashlib.sha256).hexdigest()
        return f"{offset}.{signature}"

    def _offset(self, cursor: str | None, scope: str) -> int:
        if cursor is None:
            return 0
        try:
            offset = int(cursor.split(".", 1)[0])
            if offset < 0 or not hmac.compare_digest(cursor, self._cursor(offset, scope)):
                raise ValueError
            return offset
        except (ValueError, IndexError) as error:
            raise InputRejectedError("DORIS_INVALID_ARGUMENT", "分页游标已过期或无效") from error

    @staticmethod
    def _rows(value: JsonObject) -> list[JsonObject]:
        return JSON_OBJECT_LIST_ADAPTER.validate_python(value.get("rows", []))
