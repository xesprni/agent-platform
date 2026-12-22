"""真实ORM报告入口区分可纠正样本选择与固定事实损坏，不运行模型或外部数据库。"""

import pytest
from sqlalchemy import func, select
from test_agent_history_tools import history_gateway_case as history_gateway_case
from test_history_reports import replay, report_arguments

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError, InputRejectedError

pytestmark = pytest.mark.integration


async def test_duplicate_report_selection_keeps_replays_and_accepts_corrected_call(history_gateway_case):
    """失败报告不落正文或回执；已有两个回放保留，纠正选择后生成报告。"""
    case = history_gateway_case
    first, second = await replay(case), await replay(case, "duplicate-replay")
    gateway = case.gateway()
    with pytest.raises(InputRejectedError) as rejected:
        await gateway.run(
            "history.report", report_arguments(case, [first, second]),
            "bad-selection", case.claim, case.config,
        )
    feedback = RecoverableToolErrors.message(
        rejected.value, name="history_report", tool_call_id="bad-selection",
    )
    assert feedback is not None
    assert feedback.tool_call_id == "bad-selection" and feedback.status == "error"
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(HistoryAnalysisReport).where(
            HistoryAnalysisReport.parent_run_id == case.claim.internal_id,
        )) == 0
        assert await session.scalar(select(AgentToolReceipt.id).where(
            AgentToolReceipt.run_id == case.claim.internal_id,
            AgentToolReceipt.tool_call_id == "bad-selection",
        )) is None
        assert await session.scalar(select(func.count()).select_from(Run).where(
            Run.uid.in_([first, second]), Run.tenant_id == case.actor.tenant_id,
        )) == 2
    result = await gateway.run(
        "history.report", report_arguments(case, [first]),
        "corrected-selection", case.claim, case.config,
    )
    assert result["statistics"]["sample_count"] == 1


async def test_persisted_candidate_corruption_is_not_input_feedback(history_gateway_case):
    """相同入口对不完整固定候选身份停止，不能让模型通过换参数掩盖损坏。"""
    case = history_gateway_case
    replay_id = await replay(case)
    async with case.database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(
            Run.uid == replay_id, Run.tenant_id == case.actor.tenant_id,
        ))
        assert row is not None
        row.candidate_revision = None
    with pytest.raises(DomainError) as corrupted:
        await case.gateway().run(
            "history.report", report_arguments(case, [replay_id]),
            "corrupt-fact", case.claim, case.config,
        )
    assert corrupted.value.code == "HISTORY_REPORT_INVALID"
    assert not isinstance(corrupted.value, InputRejectedError)
    assert RecoverableToolErrors.message(
        corrupted.value, name="history_report", tool_call_id="corrupt-fact",
    ) is None
