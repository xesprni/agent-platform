"""独立投递目标管理；页面在此配置地址和认证，Workflow只引用公开目标ID。"""

from fastapi import APIRouter

from agent_platform.api.common.pagination import Limit, Offset
from agent_platform.api.common.schemas import PageResponse
from agent_platform.api.dependencies import ActorDep, DatabaseDep, SettingsDep
from agent_platform.modules.deliveries.destination_history import DestinationHistoryReader
from agent_platform.modules.deliveries.destination_schemas import (
    CreateDestinationCommand,
    DestinationDeleteCommand,
    DestinationHistoryPage,
    DestinationHistoryQuery,
    DestinationKind,
    DestinationResponse,
    DestinationStateCommand,
    UpdateDestinationCommand,
)
from agent_platform.modules.deliveries.destinations import DeliveryDestinationService

router = APIRouter(prefix="/admin/riskcenter/delivery-destinations", tags=["独立投递目标"])


@router.get("", response_model=PageResponse[DestinationResponse])
async def destinations(
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
    kind: DestinationKind | None = None,
    name: str | None = None,
    enabled: bool | None = None,
    show_deleted: bool = False,
    limit: Limit = 30,
    offset: Offset = 0,
) -> dict:
    return await DeliveryDestinationService(database, settings).list(
        actor,
        kind=kind,
        name=name,
        enabled=enabled,
        show_deleted=show_deleted,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=DestinationResponse, status_code=201)
async def create(
    command: CreateDestinationCommand, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).create(command, actor)


@router.get("/{identifier}", response_model=DestinationResponse)
async def get(
    identifier: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).get(identifier, actor)


@router.patch("/{identifier}", response_model=DestinationResponse)
async def update(
    identifier: str,
    command: UpdateDestinationCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).update(identifier, command, actor)


@router.post("/{identifier}/enabled", response_model=DestinationResponse)
async def enabled(
    identifier: str,
    command: DestinationStateCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).state(
        identifier, command.expected_revision, actor, enabled=command.enabled
    )


@router.post("/{identifier}/delete", response_model=DestinationResponse)
async def delete(
    identifier: str,
    command: DestinationDeleteCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).state(
        identifier, command.expected_revision, actor, delete=True
    )


@router.post("/{identifier}/restore", response_model=DestinationResponse)
async def restore(
    identifier: str,
    command: DestinationDeleteCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> DestinationResponse:
    return await DeliveryDestinationService(database, settings).state(
        identifier, command.expected_revision, actor, restore=True
    )


@router.get("/{identifier}/history", response_model=DestinationHistoryPage)
async def history(
    identifier: str,
    actor: ActorDep,
    database: DatabaseDep,
    limit: Limit = 25,
    offset: Offset = 0,
) -> DestinationHistoryPage:
    return await DestinationHistoryReader(database).list(
        DestinationHistoryQuery(identifier=identifier, limit=limit, offset=offset), actor
    )
