"""回放薄适配，仅以权限允许的持久快照进行离线比较。"""

from typing import Any

from fastapi import APIRouter

from agent_platform.api.dependencies import (
    ActorDep,
    DatabaseDep,
    MetricsDep,
    SettingsDep,
)
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService

router = APIRouter(prefix="/admin/riskcenter/replays", tags=["快照回放"])


@router.post("")
async def replay(
    command: ReplayCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
    metrics: MetricsDep,
) -> dict[str, Any]:
    """执行原版本或指定候选，返回行为与覆盖报告。"""
    return await ReplayService(database, settings, metrics=metrics).evaluate(command, actor)


@router.get("/{run_id}")
async def report(
    run_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> dict[str, Any]:
    """按持久运行事实重新生成同一报告。"""
    return await ReplayService(database, settings).report(run_id, actor)
