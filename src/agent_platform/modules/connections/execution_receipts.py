"""外部命令的预留与观察账本，所有平台访问均为短 ORM 事务。"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.connections.doris_schemas import DatabaseToolContext
from agent_platform.modules.connections.execution_models import (
    DatabaseExecutionReceipt,
    ExecutionReceiptStatus,
)
from agent_platform.modules.connections.execution_schemas import SqlExecutionResult
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class ExecutionReservation:
    """仅新预留的调用有权发送；旧 PENDING 也只能返回未知。"""

    execution_id: str
    send: bool
    result: SqlExecutionResult | None = None
    error_code: str | None = None


@dataclass(frozen=True, kw_only=True)
class ReserveExecutionCommand:
    """副作用指纹不含调用 ID、返回行数和超时，防止未知后换 ID 自动重发。"""

    fingerprint: str
    effect_digest: str
    connection_id: str
    revision: int


class ExecutionReceiptStore:
    """先锁运行再锁回执，同一调用并发只有一位发送者，无进程内幂等假设。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    @staticmethod
    async def active(session: AsyncSession, context: DatabaseToolContext) -> Run:
        """数据库时钟校验租约；不能用应用时间复活取消、过期或旧 attempt。"""
        execution = context.execution
        row = await session.scalar(
            select(Run)
            .where(
                Run.uid == parse_public_uid(execution.run_id),
                Run.tenant_id == execution.tenant_id,
                Run.actor_id.in_(
                    select(Identity.id).where(
                        Identity.uid == parse_public_uid(execution.actor_id),
                        Identity.tenant_id == execution.tenant_id,
                    )
                ),
            )
            .with_for_update()
        )
        now = await database_now(session)
        if (
            row is None
            or row.status != RunStatus.RUNNING
            or row.attempt_token != execution.attempt_token
            or row.lease_until is None
            or row.lease_until <= now
            or (row.deadline is not None and row.deadline <= now)
        ):
            raise DomainError("STALE_ATTEMPT", "运行或执行令牌已失效，拒绝继续执行", 409)
        return row

    async def assert_active(self, context: DatabaseToolContext) -> None:
        """结果投递仍受运行 fencing 约束，事实观察不改变运行终态。"""
        async with self.database.sessions.begin() as session:
            await self.active(session, context)

    async def reserve(
        self, command: ReserveExecutionCommand, context: DatabaseToolContext
    ) -> ExecutionReservation:
        """提交 PENDING 后才允许外部 I/O；唯一键与运行行锁协调并发。"""
        if not context.tool_call_id or len(context.tool_call_id) > 160:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        async with self.database.sessions.begin() as session:
            run = await self.active(session, context)
            receipt = await session.scalar(
                select(DatabaseExecutionReceipt)
                .where(
                    DatabaseExecutionReceipt.tenant_id == context.execution.tenant_id,
                    DatabaseExecutionReceipt.run_id == run.id,
                    DatabaseExecutionReceipt.tool_call_id == context.tool_call_id,
                )
                .with_for_update()
            )
            if receipt is not None:
                if receipt.input_digest != command.fingerprint:
                    raise DomainError(
                        "TOOL_CALL_CONFLICT", "同一工具调用不能修改输入或连接修订", 409
                    )
                return ExecutionReservation(
                    execution_id=receipt.uid,
                    send=False,
                    result=SqlExecutionResult.model_validate(receipt.result)
                    if receipt.result
                    else None,
                    error_code=receipt.error_code,
                )
            unresolved = await session.scalar(
                select(DatabaseExecutionReceipt)
                .where(
                    DatabaseExecutionReceipt.tenant_id == context.execution.tenant_id,
                    DatabaseExecutionReceipt.run_id == run.id,
                    DatabaseExecutionReceipt.effect_digest == command.effect_digest,
                    DatabaseExecutionReceipt.status.in_(
                        (ExecutionReceiptStatus.PENDING, ExecutionReceiptStatus.OUTCOME_UNKNOWN)
                    ),
                )
                .order_by(DatabaseExecutionReceipt.created_at)
                .limit(1)
            )
            if unresolved is not None:
                return ExecutionReservation(
                    execution_id=unresolved.uid, send=False, error_code="DATABASE_OUTCOME_UNKNOWN"
                )
            connection_id = await session.scalar(
                select(Connection.id).where(
                    Connection.uid == parse_public_uid(command.connection_id),
                    Connection.tenant_id == context.execution.tenant_id,
                )
            )
            if connection_id is None:
                raise DomainError("CONNECTION_NOT_FOUND", "连接不存在", 404)
            execution_id = new_id()
            session.add(
                DatabaseExecutionReceipt(
                    uid=execution_id,
                    tenant_id=context.execution.tenant_id,
                    actor_id=run.actor_id,
                    run_id=run.id,
                    tool_call_id=context.tool_call_id,
                    input_digest=command.fingerprint,
                    effect_digest=command.effect_digest,
                    attempt=run.attempt,
                    attempt_token=context.execution.attempt_token,
                    connection_id=connection_id,
                    connection_revision=command.revision,
                )
            )
        return ExecutionReservation(execution_id=execution_id, send=True)

    async def observe(
        self,
        result: SqlExecutionResult,
        status: ExecutionReceiptStatus,
        context: DatabaseToolContext,
    ) -> None:
        """允许原发送 token 在取消后补充源端事实，仅更新该回执，不复活运行。"""
        async with self.database.sessions.begin() as session:
            row = await session.scalar(
                select(DatabaseExecutionReceipt)
                .where(
                    DatabaseExecutionReceipt.uid == parse_public_uid(result.execution_id),
                    DatabaseExecutionReceipt.tenant_id == context.execution.tenant_id,
                    DatabaseExecutionReceipt.run_id.in_(
                        select(Run.id).where(
                            Run.uid == parse_public_uid(context.execution.run_id),
                            Run.tenant_id == context.execution.tenant_id,
                        )
                    ),
                    DatabaseExecutionReceipt.actor_id.in_(
                        select(Identity.id).where(
                            Identity.uid == parse_public_uid(context.execution.actor_id),
                            Identity.tenant_id == context.execution.tenant_id,
                        )
                    ),
                )
                .with_for_update()
            )
            if (
                row is None
                or row.attempt_token != context.execution.attempt_token
                or row.tool_call_id != context.tool_call_id
            ):
                raise DomainError("STALE_ATTEMPT", "执行观察不属于原预留调用", 409)
            if row.status in {ExecutionReceiptStatus.COMPLETED, ExecutionReceiptStatus.REJECTED}:
                return
            row.status = status
            row.result = result.model_dump(mode="json")
            row.error_code = result.error_code
            row.source_error_code = result.source_error_code
            row.observed_at = await database_now(session)
