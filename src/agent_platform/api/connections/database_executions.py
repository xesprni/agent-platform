"""数据库执行回执核验入口；只投影当前租户当前身份的持久事实。"""

from typing import Annotated

from fastapi import APIRouter, Path, Query

from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.modules.connections.execution_reader import DatabaseExecutionReceiptReader
from agent_platform.modules.connections.execution_schemas import (
    DatabaseExecutionReceiptPage,
    DatabaseExecutionReceiptView,
    GetDatabaseExecutionReceiptQuery,
    ListDatabaseExecutionReceiptsQuery,
)

router = APIRouter(prefix="/admin/riskcenter/database-executions", tags=["数据库执行"])


@router.get("")
async def list_receipts(
    actor: ActorDep,
    session: SessionDep,
    run_id: Annotated[str, Query(min_length=1, max_length=36)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> DatabaseExecutionReceiptPage:
    """按私人 run_id 发现回执身份，只返回有界摘要，不加载完整结果行。"""
    return await DatabaseExecutionReceiptReader(session).list(
        ListDatabaseExecutionReceiptsQuery(run_id=run_id, offset=offset, limit=limit), actor
    )


@router.get("/{execution_id}")
async def get_receipt(
    execution_id: Annotated[str, Path(min_length=1, max_length=36)],
    actor: ActorDep,
    session: SessionDep,
) -> DatabaseExecutionReceiptView:
    """读取回执，无回源或重发副作用；PENDING 明确返回 unknown 完成状态。"""
    return await DatabaseExecutionReceiptReader(session).get(
        GetDatabaseExecutionReceiptQuery(execution_id=execution_id), actor
    )
