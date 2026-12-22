"""计划管理薄适配；身份来自认证依赖，业务事务由 ScheduleService 拥有。"""

from fastapi import APIRouter, Query

from agent_platform.api.dependencies import ActorDep, DatabaseDep, SettingsDep
from agent_platform.bootstrap.database import database_now
from agent_platform.modules.history.report_contracts import HistoryReportDocument
from agent_platform.modules.history.reports import HistoryReportService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.schedules.clock import ScheduleClock
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    ScheduleAnalysisReport,
    ScheduleReportQuery,
    TimetableSpec,
    UpdateScheduleCommand,
)
from agent_platform.modules.schedules.service import ScheduleService

router = APIRouter(prefix="/admin/riskcenter/schedules", tags=["定时任务"])


@router.post("/preview")
async def preview(command: TimetableSpec, actor: ActorDep, database: DatabaseDep) -> JsonObject:
    """展示同一 cron 算法的未来时刻与 DST 语义。"""
    actor.require(Permission.READ)
    async with database.sessions() as session:
        now = await database_now(session)
    return {
        "times": list(ScheduleClock().preview(command, now)),
        "cron_dialect": "5-field",
        "dst_policy": "skip_nonexistent_first_occurrence_only",
    }


@router.get("")
async def list_schedules(
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
) -> JsonObject:
    return await ScheduleService(database, settings).list(actor, offset, limit)


@router.post("")
async def create(
    command: CreateScheduleCommand, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> JsonObject:
    return await ScheduleService(database, settings).create(command, actor)


@router.get("/{schedule_id}")
async def get(
    schedule_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> JsonObject:
    return await ScheduleService(database, settings).get(schedule_id, actor)


@router.patch("/{schedule_id}")
async def update(
    schedule_id: str,
    command: UpdateScheduleCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> JsonObject:
    return await ScheduleService(database, settings).update(schedule_id, command, actor)


@router.post("/{schedule_id}/pause")
async def pause(
    schedule_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> JsonObject:
    return await ScheduleService(database, settings).set_enabled(schedule_id, False, actor)


@router.post("/{schedule_id}/resume")
async def resume(
    schedule_id: str, actor: ActorDep, database: DatabaseDep, settings: SettingsDep
) -> JsonObject:
    return await ScheduleService(database, settings).set_enabled(schedule_id, True, actor)


@router.post("/{schedule_id}/trigger")
async def trigger(
    schedule_id: str,
    command: ManualTriggerCommand,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> JsonObject:
    return await ScheduleService(database, settings).trigger(schedule_id, command, actor)


@router.get("/{schedule_id}/triggers")
async def history(
    schedule_id: str,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=30, ge=1, le=100),
) -> JsonObject:
    return await ScheduleService(database, settings).history(schedule_id, actor, offset, limit)


@router.get("/{schedule_id}/triggers/{trigger_id}/report")
async def report(
    schedule_id: str,
    trigger_id: str,
    actor: ActorDep,
    database: DatabaseDep,
    settings: SettingsDep,
) -> ScheduleAnalysisReport:
    """计划管理身份读取指定分析报告；服务层执行关联授权并记录读取审计。"""
    return await ScheduleService(database, settings).report(
        ScheduleReportQuery(schedule_id=schedule_id, trigger_id=trigger_id), actor
    )


@router.get("/{schedule_id}/triggers/{trigger_id}/reports/{report_id}")
async def artifact(
    schedule_id: str, trigger_id: str, report_id: str, actor: ActorDep, database: DatabaseDep
) -> HistoryReportDocument:
    """只读取真实触发关联的确定性产物，不暴露私人会话。"""
    return await HistoryReportService(database).read_schedule(
        schedule_id, trigger_id, report_id, actor
    )
