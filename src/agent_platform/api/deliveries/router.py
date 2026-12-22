"""结果投递API；业务与幂等由应用服务处理，公开入口只适配身份及参数。"""

from typing import Literal

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.common.schemas import PageResponse
from agent_platform.api.dependencies import ActorDep, DatabaseDep
from agent_platform.modules.deliveries.channels import (
    ChannelPage,
    DeliveryChannelKind,
    DeliveryChannelReader,
)
from agent_platform.modules.deliveries.models import DeliveryStatus
from agent_platform.modules.deliveries.schemas import (
    DeliveryAttemptResponse,
    DeliveryDetail,
    DeliveryQuery,
    DeliverySummary,
    RetryDeliveryCommand,
)
from agent_platform.modules.deliveries.service import DeliveryDefaults, DeliveryService
from agent_platform.modules.identity.schemas import Permission

router = APIRouter(prefix="/admin/riskcenter/deliveries", tags=["结果投递"])


@router.get("", response_model=PageResponse[DeliverySummary])
async def deliveries(
    actor: ActorDep,
    database: DatabaseDep,
    message: str | None = Query(default=None, max_length=DeliveryDefaults.MAX_MESSAGE_SEARCH_CHARS),
    start_at: AwareDatetime | None = None,
    end_at: AwareDatetime | None = None,
    destination_id: str | None = None,
    policy_id: str | None = None,
    run_id: str | None = None,
    status: DeliveryStatus | None = None,
    kind: Literal["kafka", "http", "websocket", "redis", "mysql"] | None = None,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict[str, object]:
    """列表只返回小摘要，按策略、运行、类型和状态在服务端筛选。"""
    return await DeliveryService(database).list(
        DeliveryQuery(
            message=message,
            start_at=start_at,
            end_at=end_at,
            destination_id=destination_id,
            policy_id=policy_id,
            run_id=run_id,
            status=status,
            kind=kind,
            limit=limit,
            offset=offset,
        ),
        actor,
    )


@router.get("/channels", response_model=ChannelPage)
async def channels(
    actor: ActorDep,
    database: DatabaseDep,
    kind: DeliveryChannelKind,
    limit: Limit = 30,
    offset: Offset = 0,
    policy_id: str | None = None,
) -> ChannelPage:
    """集中查看按 Workflow 版本发布的外部投递目标。"""
    return await DeliveryChannelReader(database).list(
        kind, actor, limit=limit, offset=offset, policy_id=policy_id
    )


@router.get("/{identifier}", response_model=DeliveryDetail)
async def delivery(identifier: str, actor: ActorDep, database: DatabaseDep) -> DeliveryDetail:
    """固定命令可能含显式选择的源字段，遵循证据data.read权限。"""
    actor.require(Permission.DATA_READ)
    return await DeliveryService(database).get(identifier, actor)


@router.get("/{identifier}/attempts", response_model=PageResponse[DeliveryAttemptResponse])
async def attempts(
    identifier: str, actor: ActorDep, database: DatabaseDep, limit: Limit = 30, offset: Offset = 0
) -> dict[str, object]:
    """读取逐次确认状态，不重新访问目标。"""
    return await DeliveryService(database).attempts(identifier, actor, limit=limit, offset=offset)


@router.post("/{identifier}/retry", response_model=DeliverySummary, status_code=202)
async def retry(
    identifier: str, command: RetryDeliveryCommand, actor: ActorDep, database: DatabaseDep
) -> DeliverySummary:
    """只排队指定目标补投，不重新执行策略，也不改变旧载荷。"""
    return await DeliveryService(database).retry(identifier, command, actor)
