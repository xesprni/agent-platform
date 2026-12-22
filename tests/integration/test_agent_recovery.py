"""真实子进程 SIGKILL 后的本机审计恢复；拒绝存活、错 attempt、异主机和缺证据。"""
import asyncio
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from deepagents import create_deep_agent
from identity_fixtures import ActorFixtureOptions, enroll_test_account, persisted_actor
from pwdlib import PasswordHash
from runtime_fixtures import extension_by_uid
from sqlalchemy import func, select
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.process_proof import (
    LocalProcessProof,
    WorkerProcessIdentity,
)
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentThread, AgentToolReceipt
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    SendMessageCommand,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.agents.writer import AgentWriterService
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, LoginCommand
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)
FIXTURE = Path(__file__).parents[1] / "fixtures/agent_crash_worker.py"


@pytest.fixture
async def recovery_operator(environment) -> Actor:
    """恢复由同租户明确管理员执行，运行拥有者仍保持普通人工账号。"""
    database, _, _, _, owner = environment
    return await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=owner.tenant_id, username=f"recovery-operator-{new_id()}", is_admin=True
        ),
    )


async def prepare(environment, *, timeout_seconds=120):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(CreatePolicyCommand(name="崩溃恢复策略", scenario=new_id()), actor)
        model = await AgentAssetService(session, settings).create_model(ModelConnectionCommand(
            capabilities=ModelCapabilities(
                streaming=True, structured_output=False, temperature=False, top_p=False
            ),
            name="仅测试模型传输",
            base_url="https://model.invalid/v1", model_ids=["test"], credential=ModelCredential(api_key="only-test")), actor)
        config = AgentConfig(model=RequestModelSelection(connection_id=model["id"], model_id="test"))
        config.memory.context_token_budget = 128000
        config.execution.max_tokens = 200000
        config.execution.timeout_seconds = timeout_seconds
        config.tools.builtin = ["rules.create_draft"]
        config.permissions.policy_ids = [policy.uid]
        profile = await AgentProfileService(session, settings).create(CreateAgentCommand(name="恢复测试助手", config=config), actor)
        await AgentProfileService(session, settings).publish(profile["id"], 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    content = json.dumps({"policy_id": policy.uid, "bundle": {"schema_version": 2, "graph": {"nodes": [
        {"id": "feature", "kind": "aggregate", "config": {"expressions": {"score": "1"}}},
        {"id": "result", "kind": "output", "bindings": {"score": "nodes.feature.score"}}], "edges": []}}})
    accepted = await conversations.send(thread["id"], SendMessageCommand(content=content, idempotency_key="crash"), actor)
    return conversations, thread, accepted, config, policy.uid


async def crash_after_side_effect(environment, run_id):
    database = environment[0]
    process = await asyncio.create_subprocess_exec(sys.executable, str(FIXTURE), run_id,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(20):
            while True:
                async with database.sessions() as session:
                    extension = await extension_by_uid(session, run_id)
                    receipt = await session.scalar(select(AgentToolReceipt).where(AgentToolReceipt.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery()))
                    if extension.model_calls >= 2 and receipt is not None:
                        assert extension.worker_pid == process.pid and extension.worker_attempt == 1
                        assert extension.writer_stopped is False and extension.checkpoint_id
                        break
                if process.returncode is not None:
                    stdout, stderr = await process.communicate()
                    pytest.fail(f"子进程提前退出：{stdout.decode()} {stderr.decode()}")
                await asyncio.sleep(0.03)
        process.kill()
        await process.wait()
        assert process.returncode != 0
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return extension.checkpoint_id, extension.tokens_reserved


async def cli(environment, tmp_path, run_id, action, *, operator: Actor):
    database, settings, _, _, _ = environment
    settings = settings.model_copy(update={"bootstrap_tenant_id": operator.tenant_id})
    password = "recovery-test-password"
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, operator.internal_id)
        identity.password_hash = PasswordHash.recommended().hash(password)
    verified = await enroll_test_account(
        database,
        settings,
        LoginCommand(username=operator.username, tenant_id=operator.tenant_id, password=password),
    )
    token_path = tmp_path / "operator-token"
    token_path.write_text(verified.response.access_token)
    token_path.chmod(0o600)
    process = await asyncio.create_subprocess_exec(sys.executable, "-m", "agent_platform.entrypoints.agent_recovery",
        "--run-id", run_id, "--expected-attempt", "1", "--action", action,
        "--reason", "真实子进程强制退出后的测试恢复", "--token-file", str(token_path),
        env={**os.environ, "AGENT_PLATFORM_BOOTSTRAP_TENANT_ID": operator.tenant_id},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=20)
    assert process.returncode == 0, (stdout.decode(), stderr.decode())
    return json.loads(stdout)


@pytest.mark.parametrize("timeout_seconds", [None, 120])
async def test_sigkill_resume_preserves_checkpoint_receipt_budget_and_message(environment, tmp_path, recovery_operator, timeout_seconds):
    database, settings, runtime, persistence, actor = environment
    conversations, _, accepted, _, policy_id = await prepare(environment, timeout_seconds=timeout_seconds)
    checkpoint, reserved = await crash_after_side_effect(environment, accepted["id"])
    result = await cli(environment, tmp_path, accepted["id"], "resume", operator=recovery_operator)
    assert result["status"] == "QUEUED" and result["proof"] == "PROCESS_ABSENT"
    async with database.sessions() as session:
        resumed = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert (resumed.deadline is None) is (timeout_seconds is None)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(accepted["id"])
    completed = await conversations.get_run(accepted["id"], actor)
    assert completed["status"] == "SUCCEEDED" and completed["writer_stopped"], completed
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.checkpoint_id == checkpoint and extension.model_calls == 3 and extension.tool_calls == 1
        assert extension.tokens_reserved == reserved + 15
        assert extension.worker_attempt == 2
        assert await session.scalar(select(func.count()).select_from(Change).where(Change.policy_id == select(Policy.id).where(Policy.uid == policy_id).scalar_subquery())) == 1
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.resource_id == accepted["id"], AuditRecord.action == "agent.recovery"))).all()
        assert len(audits) == 1 and audits[0].payload["proof"] == "PROCESS_ABSENT"
    graph = create_deep_agent(model=ScriptedModel(), checkpointer=persistence.checkpointer)
    state = await graph.aget_state({"configurable": {"thread_id": checkpoint}})
    assert sum(message.id == accepted["id"] for message in state.values["messages"]) == 1


async def test_sigkill_terminate_rotates_checkpoint_and_does_not_replay_pending_work(environment, tmp_path, recovery_operator):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted, _, policy_id = await prepare(environment)
    old_checkpoint, _ = await crash_after_side_effect(environment, accepted["id"])
    result = await cli(environment, tmp_path, accepted["id"], "terminate", operator=recovery_operator)
    assert result["status"] == "CANCELLED" and result["checkpoint_generation"] == 1
    next_run = await conversations.send(thread["id"], SendMessageCommand(content="新的安全会话轮次", idempotency_key="after-terminate"), actor)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(next_run["id"])
    output = await conversations.get_run(next_run["id"], actor)
    assert output["status"] == "SUCCEEDED" and "新的安全会话轮次" in output["result"]["content"], output
    assert policy_id in output["result"]["content"]  # 保留旧请求文本，但不能重放旧图的待执行工具。
    async with database.sessions() as session:
        extension = await extension_by_uid(session, next_run["id"])
        assert extension.checkpoint_id != old_checkpoint
        assert await session.scalar(select(func.count()).select_from(Change).where(Change.policy_id == select(Policy.id).where(Policy.uid == policy_id).scalar_subquery())) == 1
    assert await persistence.checkpointer.aget_tuple({"configurable": {"thread_id": old_checkpoint}}) is not None


async def test_recovery_refuses_live_wrong_attempt_wrong_host_and_missing_evidence(environment, recovery_operator):
    database, settings, _, _, actor = environment
    _, thread, accepted, config, _ = await prepare(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    await AgentWriterService(database).begin(claim, config)
    service = AgentRecoveryService(database, settings)
    command = RecoverAgentCommand(run_id=accepted["id"], expected_attempt=1, action="resume", reason="核验本机进程保护")
    with pytest.raises(DomainError) as ordinary:
        await service.recover(command, actor)
    assert ordinary.value.code == "FORBIDDEN"
    with pytest.raises(DomainError) as alive:
        await service.recover(command, recovery_operator)
    assert alive.value.code == "WORKER_STILL_ALIVE"
    with pytest.raises(DomainError) as attempt:
        await service.recover(command.model_copy(update={"expected_attempt": 2}), recovery_operator)
    assert attempt.value.code == "RECOVERY_ATTEMPT_CONFLICT"
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        host = extension.worker_host
        extension.worker_host = "another-host"
    with pytest.raises(DomainError) as host_error:
        await service.recover(command, recovery_operator)
    assert host_error.value.code == "WORKER_HOST_MISMATCH"
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        extension.worker_host = host
        extension.worker_process_started_at = None
    with pytest.raises(DomainError) as missing:
        await service.recover(command, recovery_operator)
    assert missing.value.code == "WORKER_EVIDENCE_MISSING"
    async with database.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        active = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        assert run.status == "RUNNING" and active.active_run_id == run.id


def test_process_proof_distinguishes_reused_pid_from_matching_live_process():
    proof = LocalProcessProof()
    current = proof.current()
    reused = WorkerProcessIdentity(host=current.host, pid=current.pid,
        process_started_at=current.process_started_at - timedelta(seconds=1))
    assert proof.prove_dead(reused) == "PID_REUSED"


async def test_recovered_queue_cancel_releases_only_after_proof_and_isolates_checkpoint(environment, tmp_path, recovery_operator):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted, _, _ = await prepare(environment)
    old_checkpoint, _ = await crash_after_side_effect(environment, accepted["id"])
    await cli(environment, tmp_path, accepted["id"], "resume", operator=recovery_operator)
    await conversations.cancel(accepted["id"], actor)
    next_run = await conversations.send(thread["id"], SendMessageCommand(content="取消恢复后新的一轮", idempotency_key="cancel-recovery"), actor)
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(next_run["id"])
    output = await conversations.get_run(next_run["id"], actor)
    assert output["status"] == "SUCCEEDED" and "取消恢复后新的一轮" in output["result"]["content"]
    assert "policy_id" in output["result"]["content"]  # 仅保留旧请求文本，不恢复待执行工具。
    async with database.sessions() as session:
        extension = await extension_by_uid(session, next_run["id"])
        assert extension.checkpoint_id != old_checkpoint


async def test_cancel_before_begin_fences_late_writer(environment):
    database, settings, _, _, actor = environment
    conversations, _, accepted, config, _ = await prepare(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    await conversations.cancel(accepted["id"], actor)
    with pytest.raises(DomainError) as stale:
        await AgentWriterService(database).begin(claim, config)
    assert stale.value.code == "STALE_ATTEMPT"
    async with database.sessions() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension.writer_stopped and extension.worker_pid is None


async def test_recovery_does_not_extend_shorter_run_deadline(environment, recovery_operator):
    database, settings, _, _, actor = environment
    _, _, accepted, config, _ = await prepare(environment)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    writers = AgentWriterService(database)
    await writers.begin(claim, config)
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        # 用本机已复用 PID 的真实创建时间差模拟死亡证据，保留 OS 验证逻辑。
        extension.worker_process_started_at -= timedelta(seconds=1)
        run = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        run.deadline = extension.worker_registered_at - timedelta(seconds=1)
    command = RecoverAgentCommand(run_id=accepted["id"], expected_attempt=1, action="resume", reason="较短计划期限不能增加恢复额度")
    with pytest.raises(DomainError) as exhausted:
        await AgentRecoveryService(database, settings).recover(command, recovery_operator)
    assert exhausted.value.code == "AGENT_TIME_BUDGET"
    assert await writers.confirm_stopped(claim) is False


async def test_terminate_does_not_load_or_reinterpret_configuration(environment, monkeypatch, recovery_operator):
    """真实死亡证明后只封存运行事实，旧协议加载器移除不能阻断安全终结。"""
    from agent_platform.modules.agents.config_loader import AgentConfigLoader

    database, settings, _, _, actor = environment
    _, _, accepted, _, _ = await prepare(environment)
    await crash_after_side_effect(environment, accepted["id"])

    def reject_any_config(*args, **kwargs):
        raise AssertionError("terminate不应解释配置或创建新图")

    monkeypatch.setattr(AgentConfigLoader, "load", reject_any_config)
    result = await AgentRecoveryService(database, settings).recover(RecoverAgentCommand(
        run_id=accepted["id"], expected_attempt=1, action="terminate",
        reason="真实进程死亡后只终结固定事实"), recovery_operator)
    assert result["status"] == "CANCELLED"
    async with database.sessions() as session:
        assert (await extension_by_uid(session, accepted["id"])).writer_stopped
