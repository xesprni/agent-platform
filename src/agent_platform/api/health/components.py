"""组件状态管理入口，使用管理台认证；公开容器探针继续独立响应。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from agent_platform.api.dependencies import ActorDep, SessionDep
from agent_platform.bootstrap.component_status import (
    ComponentKey,
    ComponentMonitor,
    ComponentStatusReport,
    SystemComponentStatus,
)

router = APIRouter(prefix="/admin/riskcenter/system/components", tags=["组件状态"])


def component_monitor(request: Request) -> ComponentMonitor:
    """取得当前 API 副本在本事件循环中创建的监测服务。"""
    return request.app.state.component_monitor


MonitorDep = Annotated[ComponentMonitor, Depends(component_monitor)]


@router.get("", response_model=ComponentStatusReport)
async def components(
    actor: ActorDep,
    session: SessionDep,
    monitor: MonitorDep,
    response: Response,
    include_async_roles: bool = False,
) -> ComponentStatusReport:
    """先释放认证连接。旧管理台严格校验组件枚举，显式请求时才返回两个新角色。"""
    response.headers["Cache-Control"] = "no-store"
    await session.rollback()
    report = await monitor.inspect(actor)
    if not include_async_roles:
        report.components = [
            item
            for item in report.components
            if item.key not in (ComponentKey.KAFKA_INGRESS, ComponentKey.RESULT_DELIVERY)
        ]
    return report


@router.post("/agent-persistence/initialize", response_model=SystemComponentStatus)
async def initialize_agent_persistence(
    actor: ActorDep,
    session: SessionDep,
    monitor: MonitorDep,
    response: Response,
) -> SystemComponentStatus:
    """仅初始化当前部署的 Agent 状态表，在同库多个副本之间互斥。"""
    response.headers["Cache-Control"] = "no-store"
    return await monitor.initialize_sdk(actor, session)
