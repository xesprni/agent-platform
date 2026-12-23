"""私人执行回执只读投影；停用连接和运行终态不妨碍原所有者核验事实。"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid, revision_pairs
from agent_platform.modules.connections.execution_models import DatabaseExecutionReceipt
from agent_platform.modules.connections.execution_schemas import (
    CompletionState,
    DatabaseExecutionReceiptPage,
    DatabaseExecutionReceiptSummary,
    DatabaseExecutionReceiptView,
    ExecutionReceiptStatus,
    GetDatabaseExecutionReceiptQuery,
    ListDatabaseExecutionReceiptsQuery,
    SqlExecutionResult,
)
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class ExecutionReceiptReadScope:
    """服务端注入当前父run及固定账号修订，空绑定不授予回执。"""

    run_id: str
    connections: tuple[tuple[str, int], ...]


class DatabaseExecutionReceiptReader:
    """仅 ORM 读取；不解析秘密、不租借外部连接、不重新执行 SQL。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(
        self,
        query: ListDatabaseExecutionReceiptsQuery,
        actor: Actor,
        *,
        scope: ExecutionReceiptReadScope | None = None,
    ) -> DatabaseExecutionReceiptPage:
        """运行归属和分页均在 ORM 限定；其他身份的运行与不存在统一 404。"""
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        owned = await self.session.scalar(
            select(Run.id).where(
                Run.uid == parse_public_uid(query.run_id),
                Run.tenant_id == actor.tenant_id,
                Run.actor_id == actor.internal_id,
            )
        )
        if owned is None:
            raise DomainError("DATABASE_EXECUTION_NOT_FOUND", "数据库执行回执不存在", 404)
        conditions = (
            DatabaseExecutionReceipt.run_id == owned,
            DatabaseExecutionReceipt.tenant_id == actor.tenant_id,
            DatabaseExecutionReceipt.actor_id == actor.internal_id,
            *self._scope_conditions(scope),
        )
        total = await self.session.scalar(
            select(func.count(DatabaseExecutionReceipt.id)).where(*conditions)
        )
        rows = await self.session.execute(
            select(
                DatabaseExecutionReceipt.uid,
                Run.uid,
                Connection.uid,
                DatabaseExecutionReceipt.connection_revision,
                DatabaseExecutionReceipt.status,
                DatabaseExecutionReceipt.result["completion_state"].as_string(),
                DatabaseExecutionReceipt.error_code,
                DatabaseExecutionReceipt.source_error_code,
                DatabaseExecutionReceipt.created_at,
                DatabaseExecutionReceipt.observed_at,
            )
            .join(Run, Run.id == DatabaseExecutionReceipt.run_id)
            .join(Connection, Connection.id == DatabaseExecutionReceipt.connection_id)
            .where(*conditions)
            .order_by(DatabaseExecutionReceipt.created_at, DatabaseExecutionReceipt.id)
            .offset(query.offset)
            .limit(query.limit)
        )
        items = [
            DatabaseExecutionReceiptSummary(
                execution_id=execution_id,
                run_id=run_id,
                connection_id=connection_id,
                connection_revision=revision,
                status=ExecutionReceiptStatus(status),
                completion_state=CompletionState(completion or CompletionState.UNKNOWN),
                error_code=error_code,
                source_error_code=source_code,
                created_at=aware(created_at),
                observed_at=aware(observed_at) if observed_at else None,
            )
            for execution_id, run_id, connection_id, revision, status, completion, error_code, source_code, created_at, observed_at in rows
        ]
        return DatabaseExecutionReceiptPage(items=items, total=total or 0)

    async def get(
        self,
        query: GetDatabaseExecutionReceiptQuery,
        actor: Actor,
        *,
        scope: ExecutionReceiptReadScope | None = None,
    ) -> DatabaseExecutionReceiptView:
        """READ+EXECUTE 且 tenant/actor 私人归属，越权与不存在统一 404。

        PENDING 只能说明发送前身份已提交，不能证明源端失败或完成；运行/连接
        停用不删除事实。凭据、attempt token、SQL/参数和内部指纹从不返回。
        """
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        record = (
            await self.session.execute(
                select(DatabaseExecutionReceipt, Run.uid, Connection.uid)
                .join(Run, Run.id == DatabaseExecutionReceipt.run_id)
                .join(Connection, Connection.id == DatabaseExecutionReceipt.connection_id)
                .where(
                    DatabaseExecutionReceipt.uid == parse_public_uid(query.execution_id),
                    DatabaseExecutionReceipt.tenant_id == actor.tenant_id,
                    DatabaseExecutionReceipt.actor_id == actor.internal_id,
                    *self._scope_conditions(scope),
                )
            )
        ).one_or_none()
        if record is None:
            raise DomainError("DATABASE_EXECUTION_NOT_FOUND", "数据库执行回执不存在", 404)
        row, run_uid, connection_uid = record
        result = SqlExecutionResult.model_validate(row.result) if row.result else None
        return DatabaseExecutionReceiptView(
            execution_id=row.uid,
            run_id=run_uid,
            connection_id=connection_uid,
            connection_revision=row.connection_revision,
            status=ExecutionReceiptStatus(row.status),
            completion_state=result.completion_state if result else CompletionState.UNKNOWN,
            result=result,
            error_code=row.error_code,
            source_error_code=row.source_error_code,
            created_at=aware(row.created_at),
            observed_at=aware(row.observed_at) if row.observed_at else None,
        )

    async def list_agent(
        self,
        query: ListDatabaseExecutionReceiptsQuery,
        actor: Actor,
        scope: ExecutionReceiptReadScope,
    ) -> DatabaseExecutionReceiptPage:
        """Agent仅限可信当前run，模型参数无法指定其他run或扩大账号绑定。"""
        if query.run_id != scope.run_id:
            raise DomainError("DATABASE_EXECUTION_NOT_FOUND", "数据库执行回执不存在", 404)
        return await self.list(query, actor, scope=scope)

    async def get_agent(
        self,
        query: GetDatabaseExecutionReceiptQuery,
        actor: Actor,
        scope: ExecutionReceiptReadScope,
    ) -> DatabaseExecutionReceiptView:
        """查询本身限定当前run和固定修订，不先读取其他运行正文再过滤。"""
        return await self.get(query, actor, scope=scope)

    @staticmethod
    def _scope_conditions(
        scope: ExecutionReceiptReadScope | None,
    ) -> tuple[ColumnElement[bool], ...]:
        if scope is None:
            return ()
        return (
            DatabaseExecutionReceipt.run_id.in_(
                select(Run.id).where(Run.uid == parse_public_uid(scope.run_id))
            ),
            select(Connection.id)
            .where(
                Connection.id == DatabaseExecutionReceipt.connection_id,
                revision_pairs(
                    Connection.uid,
                    DatabaseExecutionReceipt.connection_revision,
                    [(parse_public_uid(value), revision) for value, revision in scope.connections],
                ),
            )
            .correlate(DatabaseExecutionReceipt)
            .exists(),
        )
