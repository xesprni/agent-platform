"""账号权限数据库执行用例：预留、单次派发、事实观察与运行投递分开处理。"""

import asyncio
import time
from datetime import UTC, datetime
from typing import Protocol

from agent_platform.adapters.connectors.base import ConnectorRegistry
from agent_platform.adapters.connectors.execution import (
    CancelledBeforeSqlDispatch,
    ExecutableConnector,
    SqlAccountExecutor,
    SqlExecutionFailure,
    SqlExecutionRequest,
)
from agent_platform.bootstrap.database import Database
from agent_platform.modules.connections.doris_schemas import (
    DatabaseAccountAccess,
    DatabaseToolContext,
)
from agent_platform.modules.connections.execution_models import ExecutionReceiptStatus
from agent_platform.modules.connections.execution_receipts import (
    ExecutionReceiptStore,
    ReserveExecutionCommand,
)
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    ExecutionLimits,
    ExecutionResultKind,
    SqlExecutionCommand,
    SqlExecutionResult,
)
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import digest


class AccountAuthorization(Protocol):
    """只校验平台可用连接，源端的表列、函数及 DDL 权限不在平台复制。"""

    async def authorize(
        self, connection_id: str, context: DatabaseToolContext
    ) -> DatabaseAccountAccess: ...


class SqlExecutionService:
    """失败绝不自动重发；外部提交和平台回执之间没有分布式原子性保证。"""

    def __init__(
        self, database: Database, authorizer: AccountAuthorization, connectors: ConnectorRegistry
    ) -> None:
        self.authorizer = authorizer
        self.connectors = connectors
        self.receipts = ExecutionReceiptStore(database)

    async def execute(
        self, command: SqlExecutionCommand, context: DatabaseToolContext
    ) -> SqlExecutionResult:
        """执行固定连接；确定拒绝抛安全错误，未知抛错阻止模型继续自动尝试。"""
        started = time.monotonic()
        access = await self.authorizer.authorize(command.connection_id, context)
        connector = self.connectors.get(access.connection.kind)
        if not isinstance(connector, ExecutableConnector):
            raise DomainError("CONNECTOR_UNAVAILABLE", "该连接不支持账号执行", 503)
        request = SqlExecutionRequest(
            sql=command.sql,
            parameters=command.parameters,
            max_rows=min(command.max_rows, access.binding.max_rows),
            max_bytes=ExecutionLimits.MAX_BYTES,
            timeout_seconds=min(command.timeout_ms, access.binding.timeout_ms) / 1000,
        )
        SqlAccountExecutor.validate(request)
        fingerprint = digest(
            {
                "tool": "database.execute",
                "command": command.model_dump(mode="json"),
                "connection": access.connection.model_dump(mode="json"),
                "binding": access.binding.model_dump(mode="json"),
            }
        )
        reservation = await self.receipts.reserve(
            ReserveExecutionCommand(
                fingerprint=fingerprint,
                effect_digest=digest(
                    {
                        "connection_id": command.connection_id,
                        "revision": access.connection.revision,
                        "sql": command.sql,
                        "parameters": command.parameters,
                    }
                ),
                connection_id=command.connection_id,
                revision=access.connection.revision,
            ),
            context,
        )
        if not reservation.send:
            if reservation.error_code:
                raise DomainError(
                    reservation.error_code,
                    f"查看执行回执 {reservation.execution_id} 并核验源端状态；禁止自动重发",
                    409,
                )
            if (
                reservation.result
                and reservation.result.completion_state != CompletionState.UNKNOWN
            ):
                await self._revalidate(command.connection_id, context)
                await self.receipts.assert_active(context)
                return reservation.result
            raise DomainError(
                "DATABASE_OUTCOME_UNKNOWN",
                f"执行 {reservation.execution_id} 已预留且结果未知；先核验回执与源端，禁止自动重发或更换调用 ID 重试",
                409,
            )
        base = SqlExecutionResult(
            execution_id=reservation.execution_id,
            result_kind=ExecutionResultKind.COMMAND,
            completion_state=CompletionState.UNKNOWN,
            connection_revision=access.connection.revision,
            captured_at=datetime.now(UTC),
            evidence_ref=f"database_execution:{reservation.execution_id}",
        )
        try:
            driver = await connector.execute(access.connection, request, context.execution)
            result = base.model_copy(
                update={
                    "result_kind": driver.result_kind,
                    "columns": list(driver.columns),
                    "rows": list(driver.rows),
                    "returned_rows": len(driver.rows),
                    "truncated": driver.truncated,
                    "affected_rows": driver.affected_rows,
                    "rowcount_semantics": driver.rowcount_semantics,
                    "completion_state": driver.completion_state,
                    "credential_generation": driver.credential_generation,
                    "elapsed_ms": round((time.monotonic() - started) * 1000),
                    "captured_at": datetime.now(UTC),
                }
            )
        except asyncio.CancelledError as cancelled:
            not_sent = isinstance(cancelled.__cause__, CancelledBeforeSqlDispatch)
            await asyncio.shield(
                self.receipts.observe(
                    base.model_copy(
                        update={
                            "error_code": "DATABASE_CANCELLED_BEFORE_DISPATCH"
                            if not_sent
                            else "DATABASE_OUTCOME_UNKNOWN",
                            "completion_state": CompletionState.COMPLETED
                            if not_sent
                            else CompletionState.UNKNOWN,
                        }
                    ),
                    ExecutionReceiptStatus.REJECTED
                    if not_sent
                    else ExecutionReceiptStatus.OUTCOME_UNKNOWN,
                    context,
                )
            )
            raise
        except Exception as error:
            rejection = (
                error if isinstance(error, SqlExecutionFailure) and not error.unknown else None
            )
            code = rejection.code if rejection is not None else "DATABASE_OUTCOME_UNKNOWN"
            result = base.model_copy(
                update={
                    "error_code": code,
                    "completion_state": CompletionState.UNKNOWN
                    if rejection is None
                    else CompletionState.COMPLETED,
                    "source_error_code": error.source_code
                    if isinstance(error, SqlExecutionFailure)
                    else None,
                    "elapsed_ms": round((time.monotonic() - started) * 1000),
                    "captured_at": datetime.now(UTC),
                }
            )
            await self._observe(
                result,
                ExecutionReceiptStatus.OUTCOME_UNKNOWN
                if rejection is None
                else ExecutionReceiptStatus.REJECTED,
                context,
            )
            raise DomainError(
                code,
                f"执行 {result.execution_id} 的结果未知，先核验源端状态，禁止自动重发"
                if rejection is None
                else f"{rejection.message}；已记录执行回执",
                409 if rejection is None else rejection.status_code,
            ) from error
        await self._observe(result, ExecutionReceiptStatus.COMPLETED, context)
        # 观察可在原运行取消后保存；投递必须再次验证 live 身份与运行租约。
        await self._revalidate(command.connection_id, context)
        await self.receipts.assert_active(context)
        return result

    async def _revalidate(self, connection_id: str, context: DatabaseToolContext) -> None:
        """已执行或复用回执后不能把授权变化表述为本次未执行。"""
        try:
            await self.authorizer.authorize(connection_id, context)
        except InputRejectedError as error:
            raise DomainError(
                error.code, "执行后固定授权复验失败，请核验原回执，不得重发", 403
            ) from error

    async def _observe(
        self,
        result: SqlExecutionResult,
        status: ExecutionReceiptStatus,
        context: DatabaseToolContext,
    ) -> None:
        """回执事务失败时保留预留记录；恢复只报告未知，不重新发送外部命令。"""
        try:
            await self.receipts.observe(result, status, context)
        except Exception as error:
            raise DomainError(
                "DATABASE_OUTCOME_UNKNOWN",
                f"执行 {result.execution_id} 的回执未确认；先核验源端，禁止自动重发",
                409,
            ) from error
