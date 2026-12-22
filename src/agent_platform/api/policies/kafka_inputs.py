"""候选Kafka消息来源与预览的薄HTTP入口；不创建运行或执行外部请求。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.dependencies import ActorDep, SessionDep, SettingsDep
from agent_platform.modules.kafka_triggers.input_schemas import (
    KafkaInputPreviewCommand,
    KafkaInputPreviewResponse,
    KafkaInputSourcePage,
    KafkaInputSourcePageQuery,
    KafkaInputSourceQuery,
    KafkaInputSourceResponse,
)
from agent_platform.modules.kafka_triggers.input_sources import KafkaInputSourceService

router = APIRouter()


@router.get("/changes/{change_id}/kafka-input-sources", response_model=KafkaInputSourcePage)
async def sources(
    change_id: str,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    limit: Limit = 30,
    offset: Offset = 0,
) -> KafkaInputSourcePage:
    """分页返回候选策略的触发器元数据。"""
    return await KafkaInputSourceService(session, settings).list(
        KafkaInputSourcePageQuery(change_id=change_id, limit=limit, offset=offset), actor
    )


@router.get(
    "/changes/{change_id}/kafka-input-sources/{trigger_id}", response_model=KafkaInputSourceResponse
)
async def source(
    change_id: str,
    trigger_id: str,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
    revision: Annotated[int, Query(ge=1)],
) -> KafkaInputSourceResponse:
    """精确读取所选来源修订，不隐式升级Schema。"""
    return await KafkaInputSourceService(session, settings).get(
        KafkaInputSourceQuery(change_id=change_id, trigger_id=trigger_id, revision=revision), actor
    )


@router.post("/changes/{change_id}/kafka-input-preview", response_model=KafkaInputPreviewResponse)
async def preview(
    change_id: str,
    command: KafkaInputPreviewCommand,
    actor: ActorDep,
    session: SessionDep,
    settings: SettingsDep,
) -> KafkaInputPreviewResponse:
    """预览未保存映射，响应永远是NOT_RUN。"""
    return await KafkaInputSourceService(session, settings).preview(change_id, command, actor)
