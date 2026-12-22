"""历史报告只读HTTP入口；生成仅由受限工具调用可信统计服务。"""

from fastapi import APIRouter

from agent_platform.api.dependencies import ActorDep, DatabaseDep
from agent_platform.modules.history.report_contracts import HistoryReportDocument, HistoryReportPage
from agent_platform.modules.history.reports import HistoryReportService

router = APIRouter(prefix="/admin/riskcenter/history", tags=["历史分析报告"])


@router.get("/reports/{report_id}")
async def get_report(
    report_id: str, actor: ActorDep, database: DatabaseDep
) -> HistoryReportDocument:
    """返回本人且当前仍可见的不可变报告。"""
    return await HistoryReportService(database).read(report_id, actor)


@router.get("/agent-runs/{run_id}/reports")
async def list_run_reports(
    run_id: str, actor: ActorDep, database: DatabaseDep
) -> HistoryReportPage:
    """固定最多10条本人运行产物摘要，未加载部分明确标记截断。"""
    return await HistoryReportService(database).list_for_run(run_id, actor)
