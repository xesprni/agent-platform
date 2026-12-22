"""Agent取消/人工恢复的事务提交指标与真实middleware边界；不重复计数停写协调。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_agent_recovery import recovery_operator as recovery_operator
from test_agent_worker import environment as environment
from test_agent_worker import start

from agent_platform.adapters.agent_runtime.factory import GuardedExecution
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.agents.writer import AgentWriterService
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics

pytestmark = pytest.mark.integration


def metrics():
    return ProcessMetrics(role=ProcessRole.WORKER, instrumented=frozenset(MetricName))


def terminals(recorder):
    return sum(row.total for row in recorder.snapshot().series if row.name == MetricName.RUN_TERMINALS)


@pytest.mark.parametrize("action", ["cancel", "recover"])
async def test_agent_terminal_metrics_wait_for_outer_commit(environment, monkeypatch, action, recovery_operator):
    database, settings, _, _, actor = environment
    _, _, accepted = await start(environment)
    recorder = metrics()
    if action == "recover":
        claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
        await AgentWriterService(database).begin(claim, AgentConfigLoader.load(claim.bundle["config"]).config)
        service = AgentRecoveryService(database, settings, metrics=recorder)
        # 此测试只替换死亡证明；真实SIGKILL证据由test_agent_recovery覆盖。
        monkeypatch.setattr(service.processes, "prove_dead", lambda identity: "PROCESS_ABSENT")
        async def perform():
            return await service.recover(RecoverAgentCommand(run_id=accepted["id"], expected_attempt=1,
                action="terminate", reason="验证提交后才发出指标"), recovery_operator)
    else:
        service = ConversationService(database, settings, metrics=recorder)
        async def perform():
            return await service.cancel(accepted["id"], actor)
    fail = True
    def reject(session):
        if fail and session.bind is database.engine.sync_engine:
            raise RuntimeError("synthetic commit failure")
    event.listen(Session, "before_commit", reject)
    try:
        with pytest.raises(RuntimeError, match="synthetic"):
            await perform()
        assert terminals(recorder) == 0
        fail = False
        await perform()
        assert terminals(recorder) == 1
        if action == "cancel":
            await perform()
        else:
            with pytest.raises(DomainError):
                await perform()
        assert terminals(recorder) == 1
    finally:
        event.remove(Session, "before_commit", reject)


@pytest.mark.parametrize("outcome", ["success", "returned_error", "command_error", "domain_error", "cancel"])
async def test_actual_tool_middleware_records_returned_error_and_propagates_exceptions(outcome):
    recorder = metrics()
    gateway = SimpleNamespace(access=SimpleNamespace(authorize=AsyncMock()))
    middleware = GuardedExecution(gateway=gateway, budget=SimpleNamespace(reserve_tool=AsyncMock()),
        conversations=SimpleNamespace(append_event=AsyncMock()), claim=SimpleNamespace(mode="CHAT"),
        allowed_tools=frozenset({"rules_list"}), concurrency=1, metrics=recorder)
    request = SimpleNamespace(tool_call={"name":"rules_list", "args":{}}, runtime=SimpleNamespace(tool_call_id="private-id"))
    async def handler(request):
        if outcome == "domain_error":
            raise DomainError("SYNTHETIC", "private error body", 403)
        if outcome == "cancel":
            raise asyncio.CancelledError()
        if outcome == "command_error":
            return Command(update={"messages": [ToolMessage(content="private tool error", tool_call_id="private-id", status="error")]})
        return ToolMessage(content="private tool output", tool_call_id="private-id", status="error" if outcome == "returned_error" else "success")
    if outcome in {"domain_error", "cancel"}:
        with pytest.raises(DomainError if outcome == "domain_error" else asyncio.CancelledError):
            await middleware.execute_tool_call(request, handler)
    else:
        result = await middleware.execute_tool_call(request, handler)
        if outcome == "command_error":
            assert isinstance(result, Command)
        else:
            assert result.status == ("error" if outcome == "returned_error" else "success")
        completed = middleware.conversations.append_event.call_args.args[2]
        assert completed["status"] == ("error" if outcome in {"returned_error", "command_error"} else "success")
    snapshot = recorder.snapshot()
    rows = [row for row in snapshot.series if row.name == MetricName.TOOL_CALLS]
    assert len(rows) == 1 and rows[0].total == 1
    assert rows[0].labels[0] == "rules"
    assert rows[0].labels[1] == {"success":"success", "returned_error":"error", "command_error":"error",
                               "domain_error":"rejected", "cancel":"cancelled"}[outcome]
    assert "private" not in snapshot.model_dump_json()
