"""本机运维恢复用例：真实进程死亡证明、精确 attempt、审计和 checkpoint 隔离。"""
from typing import Literal

from pydantic import Field
from sqlalchemy import select

from agent_platform.adapters.agent_runtime.process_proof import (
    LocalProcessProof,
    WorkerProcessIdentity,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.models import AgentEvent, AgentRun, AgentThread
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.metrics import RunMetricReceipt
from agent_platform.modules.runs.models import Run, RunAttempt, RunStatus
from agent_platform.modules.runs.schemas import AgentRecoveryCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder


class RecoverAgentCommand(StrictModel):
    """只供本机 CLI；expected_attempt 与 reason 必填，不能由模型工具调用。"""

    run_id: str
    expected_attempt: int = Field(ge=1)
    action: Literal["resume", "terminate"]
    reason: str = Field(min_length=5, max_length=2000)


class AgentRecoveryService:
    """持有 thread/run 行锁期间验证本机进程；不读取模型内容，不自动推断存活状态。"""

    def __init__(self, database: Database, settings: Settings, *, metrics: MetricsRecorder | None = None) -> None:
        self.database, self.settings = database, settings
        self.runs = RunService(database, settings, metrics=metrics)
        self.processes = LocalProcessProof()

    async def recover(self, command: RecoverAgentCommand, operator: Actor) -> JsonObject:
        """死亡证明无法获得时不修改任何状态；恢复不会增加模型、工具或 token 配额。"""
        operator.require(Permission.IDENTITY_MANAGE)
        operator.require(Permission.EXECUTE)
        receipt = RunMetricReceipt()
        async with self.database.sessions.begin() as session:
            identity = await session.scalar(select(Identity).where(Identity.id == operator.internal_id,
                Identity.tenant_id == operator.tenant_id, Identity.enabled.is_(True)))
            if identity is None or identity.kind != "human":
                raise DomainError("RECOVERY_OPERATOR_REQUIRED", "恢复要求已认证且有效的人工运维身份", 403)
            current = await AuthorizationReader(session).actor(identity)
            actor = operator.model_copy(update={"permissions": current.permissions & operator.permissions})
            actor.require(Permission.IDENTITY_MANAGE)
            actor.require(Permission.EXECUTE)
            extension = await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id).where(Run.uid == parse_public_uid(command.run_id), Run.tenant_id == actor.tenant_id))
            if extension is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            thread = await session.scalar(select(AgentThread).where(AgentThread.id == extension.thread_id,
                AgentThread.tenant_id == actor.tenant_id).with_for_update())
            if thread is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            await AgentProfileAccess.require_by_id(session, thread.profile_id, actor, execution=command.action == "resume", lock=command.action == "resume")
            run = await session.scalar(select(Run).where(Run.uid == parse_public_uid(command.run_id),
                Run.tenant_id == actor.tenant_id, Run.kind == "AGENT").with_for_update())
            extension = await session.get(AgentRun, extension.run_id, populate_existing=True)
            if run is None or extension is None or thread.active_run_id != extension.run_id:
                raise DomainError("RECOVERY_STATE_CONFLICT", "会话已不由目标运行占用", 409)
            if run.attempt != command.expected_attempt or extension.worker_attempt != command.expected_attempt:
                raise DomainError("RECOVERY_ATTEMPT_CONFLICT", "运行 attempt 已变化或缺少对应写入者证据", 409)
            if extension.writer_stopped:
                raise DomainError("RECOVERY_NOT_NEEDED", "执行器已经确认停止，请使用普通会话处理入口", 409)
            if not extension.worker_host or extension.worker_pid is None or extension.worker_process_started_at is None or extension.worker_registered_at is None:
                raise DomainError("WORKER_EVIDENCE_MISSING", "历史运行缺少可验证进程身份，禁止自动恢复", 409)
            proof = self.processes.prove_dead(WorkerProcessIdentity(host=extension.worker_host,
                pid=extension.worker_pid, process_started_at=extension.worker_process_started_at))
            now = await database_now(session)
            attempt = await session.scalar(select(RunAttempt).where(RunAttempt.run_id == run.id, RunAttempt.attempt == run.attempt))
            stopped_at = attempt.ended_at if attempt and attempt.ended_at else now
            if extension.budget_deadline is not None:
                stopped_at = min(stopped_at, extension.budget_deadline)
            # SIGKILL 没有可靠退出时刻：保守计入到核验时刻（上限原活动 deadline），不赠送未知耗时。
            elapsed = max(0, (stopped_at - extension.worker_registered_at).total_seconds())
            consumed = round(extension.execution_seconds + elapsed, 6)
            # 计划/统一 run 的期限可能比 Profile 短，恢复不得重新赠送两者的差额。
            deadlines = [value for value in (run.deadline, extension.budget_deadline) if value is not None]
            active_deadline = min(deadlines) if deadlines else None
            # 终结只封存已持久运行事实，不重建图或解释旧配置；移除旧协议后仍须可安全收尾。
            remaining: float | None = 0.0
            if command.action == "resume":
                config = AgentConfigLoader.load(run.bundle["config"]).config
                limits = []
                if config.execution.timeout_seconds is not None:
                    limits.append(config.execution.timeout_seconds - consumed)
                if active_deadline is not None:
                    limits.append((active_deadline - stopped_at).total_seconds())
                remaining = max(0, min(limits)) if limits else None
            waiting = command.action == "resume" and run.status == RunStatus.WAITING_APPROVAL
            if not waiting:
                receipt = await self.runs.recover_agent_in_transaction(session, AgentRecoveryCommand(
                    run_id=run.uid, expected_attempt=command.expected_attempt, action=command.action,
                    remaining_seconds=remaining), actor)
            extension.execution_seconds = consumed
            extension.writer_stopped = True
            if command.action == "resume":
                extension.recovery_requested = not waiting
            else:
                # 不删除旧 checkpoint；新 generation 永远不会再读取旧 pending 副作用。
                thread.checkpoint_generation += 1
                thread.active_run_id = None
                extension.recovery_requested = False
                extension.resume_payload = None
            extension.event_sequence += 1
            payload: JsonObject = {"action": command.action, "expected_attempt": command.expected_attempt,
                "proof": proof, "worker_host": extension.worker_host, "worker_pid": extension.worker_pid,
                "process_started_at": extension.worker_process_started_at.isoformat(), "reason": command.reason,
                "checkpoint_generation": thread.checkpoint_generation, "remaining_seconds": remaining,
                "status": run.status}
            session.add(AgentEvent(run_id=run.id, sequence=extension.event_sequence, type="run.recovery", payload=payload))
            record_audit(session, actor, AuditEvent(action="agent.recovery", resource_id=run.uid, payload=payload))
            result: JsonObject = {"run_id": run.uid, "status": run.status, "attempt": run.attempt,
                    "action": command.action, "proof": proof, "checkpoint_generation": thread.checkpoint_generation}

        receipt.emit(self.runs.metrics)
        return result
