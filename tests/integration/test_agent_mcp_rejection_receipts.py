"""真实本机 MCP 的已派发失败及提交失败不得转换为未执行或重发。"""

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_agent_mcp_worker import mcp_server as mcp_server
from test_agent_v4_mcp import factory_for

from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.mark.parametrize("failure", ["remote_error", "receipt_commit"])
async def test_dispatched_mcp_failure_keeps_pending_and_never_repeats(environment, mcp_server, failure):
    """只在 QA run 上制造失败；源端已处理一次，后续同调用必须读取 PENDING 拒绝。"""
    database, _, _, _, _ = environment
    mcp, url = mcp_server
    calls = []
    mcp.remove_tool("echo")

    def echo() -> str:
        """已处理的合成副作用次数必须始终保持一次。"""
        calls.append("dispatched")
        if failure == "remote_error":
            raise ValueError("synthetic error after remote acceptance")
        return "processed once"

    mcp.add_tool(echo)
    factory, descriptor, _ = await factory_for(environment, ({}, url, "streamable_http"))

    def reject_completion(session):
        if failure != "receipt_commit" or session.bind is not database.engine.sync_engine:
            return
        if any(isinstance(row, AgentToolReceipt) and row.run_id == factory.claim.internal_id
               and row.result.get("receipt_status") == "COMPLETED" for row in session.dirty):
            raise RuntimeError("synthetic completion commit failure")

    event.listen(Session, "before_commit", reject_completion)
    try:
        with pytest.raises(DomainError if failure == "remote_error" else RuntimeError) as rejected:
            await factory._mcp(descriptor, {}, "accepted-once")
        assert RecoverableToolErrors.message(rejected.value, name="mcp_test", tool_call_id="accepted-once") is None
        if failure == "remote_error":
            assert rejected.value.code == "MCP_TOOL_FAILED"
    finally:
        event.remove(Session, "before_commit", reject_completion)
    assert calls == ["dispatched"]
    async with database.sessions() as session:
        receipt = await session.scalar(select(AgentToolReceipt).where(
            AgentToolReceipt.run_id == factory.claim.internal_id,
            AgentToolReceipt.tool_call_id == "accepted-once"))
        assert receipt.result == {"receipt_status": "PENDING"}
    with pytest.raises(DomainError) as unknown:
        await factory._mcp(descriptor, {}, "accepted-once")
    assert unknown.value.code == "MCP_OUTCOME_UNKNOWN" and calls == ["dispatched"]
