"""真实 MCP/SDK 双中断；旧人工决定不能在故障恢复后批准下一项外部副作用。"""
import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest
from runtime_fixtures import extension_by_uid
from sqlalchemy import select
from test_agent_mcp_worker import prepare
from test_agent_recovery import recovery_operator as recovery_operator

from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.agents.schemas import ResumeAgentCommand
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker", "test_agent_mcp_worker")
FIXTURE = Path(__file__).parents[1] / "fixtures/agent_interrupt_crash.py"
spec = importlib.util.spec_from_file_location("interrupt_fixture", FIXTURE)
assert spec is not None and spec.loader is not None
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


async def setup(environment, mcp_server):
    mcp, url = mcp_server
    calls = []
    mcp.remove_tool("echo")

    def echo() -> str:
        """合成远端副作用计数，验证两次独立人工决定。"""
        calls.append("echo")
        return "已记录一次测试副作用"

    mcp.add_tool(echo)
    conversations, accepted, worker = await prepare(environment, url)
    worker.model_override = fixture.TwoInterruptModel(wire=worker.model_override.action)
    return conversations, accepted, worker, calls


async def test_two_interrupts_require_two_distinct_decisions_and_reject_is_scoped(environment, mcp_server):
    database, _, _, _, actor = environment
    conversations, accepted, worker, calls = await setup(environment, mcp_server)
    await worker.execute(accepted["id"])
    async with database.sessions() as session:
        first = (await session.scalar(select(Run).where(Run.uid == accepted["id"]))).pause_payload
    assert calls == [] and first["interrupt_bindings"]
    first_card = (await conversations.get_run(accepted["id"], actor))["pending_approval"]
    assert first_card["actions"] == [{
        "name": worker.model_override.wire, "description": "调用 MCP 工具 echo", "args": {},
    }]
    first_command = ResumeAgentCommand(decision="approve", expected_attempt=first_card["attempt"])
    queued = await conversations.resume(accepted["id"], first_command, actor)
    assert "pending_approval" not in queued
    await worker.execute(accepted["id"])
    assert calls == ["echo"]
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        extension = await extension_by_uid(session, accepted["id"])
        assert row.status == "WAITING_APPROVAL" and extension.resume_payload is None
        assert first["interrupts"] == row.pause_payload["interrupts"]
        assert set(first["interrupt_bindings"]).isdisjoint(row.pause_payload["interrupt_bindings"])
    second_card = (await conversations.get_run(accepted["id"], actor))["pending_approval"]
    assert second_card["actions"] == first_card["actions"]
    assert second_card["attempt"] > first_card["attempt"]
    with pytest.raises(DomainError) as stale:
        await conversations.resume(accepted["id"], first_command, actor)
    assert (stale.value.code, stale.value.status_code) == ("APPROVAL_ATTEMPT_CONFLICT", 409)
    assert (await conversations.get_run(accepted["id"], actor))["pending_approval"] == second_card
    await conversations.resume(accepted["id"], ResumeAgentCommand(
        decision="reject", expected_attempt=second_card["attempt"],
    ), actor)
    await worker.execute(accepted["id"])
    assert calls == ["echo"]
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"


async def test_sigkill_after_second_checkpoint_never_replays_first_approval(environment, mcp_server, recovery_operator):
    database, settings, _, _, actor = environment
    conversations, accepted, worker, calls = await setup(environment, mcp_server)
    await worker.execute(accepted["id"])
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    async with database.sessions() as session:
        first_decision = (await extension_by_uid(session, accepted["id"])).resume_payload
    child = await asyncio.create_subprocess_exec(sys.executable, str(FIXTURE), accepted["id"],
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(20):
            line = await child.stdout.readline()
            if b"SECOND_INTERRUPT_CHECKPOINT_COMMITTED" not in line:
                _, stderr = await child.communicate()
                pytest.fail(f"未抵达故障点：{line.decode()} {stderr.decode()}")
        assert calls == ["echo"]
        child.kill()
        await child.wait()
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.resume_payload == first_decision and not extension.writer_stopped
        assert extension.worker_attempt == 2
    recovered = await AgentRecoveryService(database, settings).recover(RecoverAgentCommand(
        run_id=accepted["id"], expected_attempt=2, action="resume", reason="确认测试子进程死亡，恢复第二中断"), recovery_operator)
    assert recovered["status"] == "QUEUED"
    await worker.execute(accepted["id"])
    waiting = await conversations.get_run(accepted["id"], actor)
    assert waiting["status"] == "WAITING_APPROVAL" and calls == ["echo"], waiting
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert extension.resume_payload is None
        assert set(first_decision["interrupt_bindings"]).isdisjoint(row.pause_payload["interrupt_bindings"])
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "SUCCEEDED"
    assert calls == ["echo", "echo"]
    async with database.sessions() as session:
        receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == accepted["id"]).scalar_subquery()))).all()
        assert len(receipts) == 2 and all(item.result["receipt_status"] == "COMPLETED" for item in receipts)


@pytest.mark.parametrize("mutation", ["legacy", "different_action", "different_checkpoint", "subset"])
async def test_unbound_or_mismatched_decision_returns_to_human_wait_without_side_effect(environment, mcp_server, mutation):
    database, _, _, _, actor = environment
    conversations, accepted, worker, calls = await setup(environment, mcp_server)
    await worker.execute(accepted["id"])
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="approve"), actor)
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        payload = dict(extension.resume_payload)
        if mutation == "legacy":
            payload.pop("interrupt_bindings")
        elif mutation == "different_action":
            payload["interrupt_bindings"] = {key: "different-action-digest" for key in payload["interrupt_bindings"]}
        elif mutation == "different_checkpoint":
            payload["checkpoint_id"] = "different-generation"
        else:
            payload["interrupt_bindings"] = {**payload["interrupt_bindings"], "another-interrupt": "unrelated"}
        extension.resume_payload = payload
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
    assert calls == []
    async with database.sessions() as session:
        assert (await extension_by_uid(session, accepted["id"])).resume_payload is None
