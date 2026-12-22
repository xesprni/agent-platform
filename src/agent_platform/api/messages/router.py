"""消息台账薄入口：身份、输入和公开响应在此适配，业务由应用服务处理。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.dependencies import ActorDep, DatabaseDep, SettingsDep
from agent_platform.modules.messages.contracts import MessageAction
from agent_platform.modules.messages.operations import MessageOperations
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import (
    MessageAttemptResponse,
    MessageOperationCommand,
    MessageOperationResponse,
    MessagePage,
    MessagePayloadResponse,
    MessageQuery,
    MessageReplayCommand,
    MessageReprocessCommand,
    MessageResponse,
    MessageStatistics,
)

router = APIRouter(prefix="/admin/riskcenter", tags=["Kafka消息"])
MessageQueryDep = Annotated[MessageQuery, Query()]


@router.get("/kafka/messages", response_model=MessagePage[MessageResponse])
async def messages(
    query: MessageQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageResponse]:
    """按策略/状态/来源/时间分页，不携带原文。"""
    return await MessageReader(database).list(query, actor)


@router.get("/kafka/messages/statistics", response_model=MessageStatistics)
async def statistics(
    query: MessageQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessageStatistics:
    """查看当前筛选下的持久积压和保存体积，不加载原文。"""
    return await MessageReader(database).statistics(query, actor)


@router.get("/kafka/messages/{message_id}", response_model=MessageResponse)
async def message(message_id: str, actor: ActorDep, database: DatabaseDep) -> MessageResponse:
    """读取可见消息摘要，不能借此获取原文。"""
    return await MessageReader(database).get(message_id, actor)


@router.get("/kafka/messages/{message_id}/payload", response_model=MessagePayloadResponse)
async def payload(
    message_id: str, actor: ActorDep, database: DatabaseDep
) -> MessagePayloadResponse:
    """独立 data.read 权限保护二进制原文及 headers。"""
    return await MessageReader(database).payload(message_id, actor)


@router.get(
    "/kafka/messages/{message_id}/operations", response_model=MessagePage[MessageOperationResponse]
)
async def operations(
    message_id: str, query: MessageQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageOperationResponse]:
    """查看操作与关联运行，不发起恢复。"""
    return await MessageReader(database).operations(message_id, query, actor)


@router.get(
    "/kafka/messages/{message_id}/attempts", response_model=MessagePage[MessageAttemptResponse]
)
async def attempts(
    message_id: str, query: MessageQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageAttemptResponse]:
    """读取接收提交尝试，不与 Worker 运行尝试混淆。"""
    return await MessageReader(database).attempts(message_id, query, actor)


@router.post("/kafka/messages/{message_id}/retry", response_model=MessageOperationResponse)
async def retry(
    message_id: str,
    command: MessageOperationCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """重试原先暂时失败的提交，已接受消息只关联首个运行。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.RETRY
    )


@router.post("/kafka/messages/{message_id}/reprocess", response_model=MessageOperationResponse)
async def reprocess(
    message_id: str,
    command: MessageReprocessCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """新建正式运行；同次确认幂等，来源证据不覆盖。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.REPROCESS
    )


@router.post("/kafka/messages/{message_id}/replay", response_model=MessageOperationResponse)
async def replay(
    message_id: str,
    command: MessageReplayCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """持久接受快照回放，由现有调度执行；不在 HTTP 事务中执行策略。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.REPLAY
    )


@router.get("/runs/{run_id}/messages", response_model=MessagePage[MessageResponse])
async def run_messages(
    run_id: str, query: MessageQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageResponse]:
    """从已授权运行反查全部关联消息。"""
    return await MessageReader(database).list(query, actor, run_id=run_id)
