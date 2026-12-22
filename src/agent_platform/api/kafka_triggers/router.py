"""Kafka 触发器、共享订阅及精确策略分支的薄 HTTP 适配。"""

from typing import Annotated

from fastapi import APIRouter, Query

from agent_platform.api.dependencies import ActorDep, DatabaseDep, SettingsDep
from agent_platform.modules.kafka_triggers.direct_schemas import (
    CreateDirectTopicCommand,
    DirectTopicConnectionResponse,
    UpdateDirectTopicCommand,
)
from agent_platform.modules.kafka_triggers.direct_service import (
    DirectKafkaTopicService,
    DirectTopicConfigurationResponse,
)
from agent_platform.modules.kafka_triggers.reader import KafkaRouteReader
from agent_platform.modules.kafka_triggers.routing_preview import MessageRoutingPreview
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    CreateTopicRoutesCommand,
    KafkaSubscriptionResponse,
    KafkaTriggerQuery,
    KafkaTriggerResponse,
    KafkaTriggerRevisionResponse,
    MessageRouteResponse,
    MessageRoutesPreviewResponse,
    PreviewMessageRoutesCommand,
    SetKafkaTriggerEnabledCommand,
    UpdateKafkaSubscriptionCommand,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.modules.messages.contracts import MessageAction
from agent_platform.modules.messages.operations import MessageOperations
from agent_platform.modules.messages.schemas import (
    MessageAttemptResponse,
    MessageOperationCommand,
    MessageOperationResponse,
    MessagePage,
    MessageQuery,
    MessageReplayCommand,
    MessageReprocessCommand,
)

router = APIRouter(prefix="/admin/riskcenter/kafka", tags=["Kafka触发器"])
TriggerQueryDep = Annotated[KafkaTriggerQuery, Query()]
RouteQueryDep = Annotated[MessageQuery, Query()]


@router.post("/direct-topics", response_model=DirectTopicConfigurationResponse)
async def create_direct_topic(
    command: CreateDirectTopicCommand, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> DirectTopicConfigurationResponse:
    return await DirectKafkaTopicService(database, settings).create(command, actor)


@router.get(
    "/direct-topics/operations/{operation_id}", response_model=DirectTopicConfigurationResponse
)
async def direct_topic_operation(
    operation_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> DirectTopicConfigurationResponse:
    return await DirectKafkaTopicService(database, settings).by_operation(operation_id, actor)


@router.get(
    "/subscriptions/{subscription_id}/connection", response_model=DirectTopicConnectionResponse
)
async def direct_topic_source(
    subscription_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> DirectTopicConnectionResponse:
    return await DirectKafkaTopicService(database, settings).source(subscription_id, actor)


@router.patch("/direct-topics/routes/{route_id}", response_model=DirectTopicConfigurationResponse)
async def update_direct_topic(
    route_id: str,
    command: UpdateDirectTopicCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> DirectTopicConfigurationResponse:
    return await DirectKafkaTopicService(database, settings).update(route_id, command, actor)


@router.get("/triggers", response_model=MessagePage[KafkaTriggerResponse])
async def triggers(
    query: TriggerQueryDep, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> MessagePage[KafkaTriggerResponse]:
    """按来源/Topic/策略查询触发器，不返回秘密。"""
    return await KafkaTriggerService(database, settings).list(query, actor)


@router.post("/triggers", response_model=KafkaTriggerResponse)
async def create_trigger(
    command: CreateKafkaTriggerCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> KafkaTriggerResponse:
    """显式创建 Topic 与策略绑定，首次订阅必须选择消费起点。"""
    return await KafkaTriggerService(database, settings).create(command, actor)


@router.post("/topic-routes", response_model=MessagePage[KafkaTriggerResponse])
async def create_topic_routes(
    command: CreateTopicRoutesCommand, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> MessagePage[KafkaTriggerResponse]:
    """一次提交同一 Topic 的全部新增路由；任何失败均回滚。"""
    return await KafkaTriggerService(database, settings).create_topic_routes(command, actor)


@router.post("/routing-preview", response_model=MessageRoutesPreviewResponse)
async def preview_routes(
    command: PreviewMessageRoutesCommand, actor: ActorDep, database: DatabaseDep
) -> MessageRoutesPreviewResponse:
    """只预览样例命中，不连接 Broker 或执行 Workflow。"""
    return await MessageRoutingPreview(database).preview(command, actor)


@router.get("/triggers/{trigger_id}", response_model=KafkaTriggerResponse)
async def trigger(
    trigger_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> KafkaTriggerResponse:
    """读取触发器公开配置及关联名称。"""
    return await KafkaTriggerService(database, settings).get(trigger_id, actor)


@router.patch("/triggers/{trigger_id}", response_model=KafkaTriggerResponse)
async def update_trigger(
    trigger_id: str,
    command: UpdateKafkaTriggerCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> KafkaTriggerResponse:
    """CAS 修改配置，只影响新消息匹配。"""
    return await KafkaTriggerService(database, settings).update(trigger_id, command, actor)


@router.post("/triggers/{trigger_id}/enabled", response_model=KafkaTriggerResponse)
async def trigger_enabled(
    trigger_id: str,
    command: SetKafkaTriggerEnabledCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> KafkaTriggerResponse:
    """按修订启停；已接收分支不被取消。"""
    return await KafkaTriggerService(database, settings).set_enabled(trigger_id, command, actor)


@router.get(
    "/triggers/{trigger_id}/revisions", response_model=MessagePage[KafkaTriggerRevisionResponse]
)
async def trigger_revisions(
    trigger_id: str,
    query: TriggerQueryDep,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessagePage[KafkaTriggerRevisionResponse]:
    """有界读取不可变公开修订。"""
    return await KafkaTriggerService(database, settings).revisions(trigger_id, query, actor)


@router.get("/subscriptions", response_model=MessagePage[KafkaSubscriptionResponse])
async def subscriptions(
    query: TriggerQueryDep, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> MessagePage[KafkaSubscriptionResponse]:
    """选择 Topic 时读取共享订阅及既有消费起点。"""
    return await KafkaSubscriptionService(database, settings).list(query, actor)


@router.patch("/subscriptions/{subscription_id}", response_model=KafkaSubscriptionResponse)
async def update_subscription(
    subscription_id: str,
    command: UpdateKafkaSubscriptionCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> KafkaSubscriptionResponse:
    """所有触发器停用后可切换共享公开修订，位置不重置。"""
    return await KafkaSubscriptionService(database, settings).update(
        subscription_id, command, actor
    )


@router.get("/messages/{message_id}/routes", response_model=MessagePage[MessageRouteResponse])
async def message_routes(
    message_id: str, query: RouteQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageRouteResponse]:
    """分页查看同一原文命中的各策略处理事实。"""
    return await KafkaRouteReader(database).list(message_id, query, actor)


@router.get(
    "/messages/{message_id}/routes/{route_id}/attempts",
    response_model=MessagePage[MessageAttemptResponse],
)
async def route_attempts(
    message_id: str, route_id: str, query: RouteQueryDep, actor: ActorDep, database: DatabaseDep
) -> MessagePage[MessageAttemptResponse]:
    """读取精确策略分支的接受尝试。"""
    return await KafkaRouteReader(database).attempts(message_id, route_id, query, actor)


@router.post(
    "/messages/{message_id}/routes/{route_id}/retry", response_model=MessageOperationResponse
)
async def retry_route(
    message_id: str,
    route_id: str,
    command: MessageOperationCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """只重试选中策略的首次接受，其他分支不重复执行。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.RETRY, route_id=route_id
    )


@router.post(
    "/messages/{message_id}/routes/{route_id}/reprocess", response_model=MessageOperationResponse
)
async def reprocess_route(
    message_id: str,
    route_id: str,
    command: MessageReprocessCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """按选中策略的原运行创建新正式运行。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.REPROCESS, route_id=route_id
    )


@router.post(
    "/messages/{message_id}/routes/{route_id}/replay", response_model=MessageOperationResponse
)
async def replay_route(
    message_id: str,
    route_id: str,
    command: MessageReplayCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> MessageOperationResponse:
    """仅回放选中策略的关联快照，不重新采集或外发。"""
    return await MessageOperations(database, settings).execute(
        message_id, command, actor, action=MessageAction.REPLAY, route_id=route_id
    )
