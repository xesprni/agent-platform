"""SDK 写入者登记与关闭确认，fencing 必须早于任何 checkpoint/Store 写入。"""
from sqlalchemy import select

from agent_platform.adapters.agent_runtime.process_proof import LocalProcessProof
from agent_platform.bootstrap.database import Database, database_now
from agent_platform.modules.agents.models import AgentRun, AgentThread
from agent_platform.modules.agents.purge import PurgeState
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


def checkpoint_identifier(claim: RunClaim, config: AgentConfig, generation: int = 0) -> str:
    """generation=0 保留已有命名空间；终止故障 run 后以新 generation 隔离旧任务。"""
    scope: JsonObject = {"tenant": claim.context.tenant_id, "actor": claim.context.actor_id,
                        "thread": claim.inputs["thread_id"] if config.memory.enabled else claim.run_id}
    if generation:
        scope["generation"] = generation
    return digest(scope)


class AgentWriterService:
    """同一个 run 的 begin/confirm 与取消通过 run 行锁排序，不依赖进程内锁。"""

    def __init__(self, database: Database) -> None:
        self.database = database
        self.processes = LocalProcessProof()

    async def begin(self, claim: RunClaim, config: AgentConfig) -> str:
        """注册成功后才可启动 SDK；取消先提交时 fencing 拒绝，绝无迟到 SDK 写。"""
        process = self.processes.current()
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, claim)
            extension = await session.get(AgentRun, claim.internal_id)
            if extension is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent 运行扩展不存在", 409)
            thread = await session.get(AgentThread, extension.thread_id)
            if thread is None or thread.active_run_id != claim.internal_id or thread.purge_state != PurgeState.ACTIVE:
                raise DomainError("AGENT_WRITER_CONFLICT", "会话不再由本运行占用", 409)
            extension.worker_host = process.host
            extension.worker_pid = process.pid
            extension.worker_process_started_at = process.process_started_at
            extension.worker_attempt = claim.attempt
            extension.worker_registered_at = await database_now(session)
            extension.writer_stopped = False
            if extension.checkpoint_id is None:
                extension.checkpoint_id = checkpoint_identifier(claim, config, thread.checkpoint_generation)
            return extension.checkpoint_id

    async def confirm_stopped(self, claim: RunClaim) -> bool:
        """仅当前进程、确切 attempt 可确认图排空；旧清理不能确认新 attempt。"""
        process = self.processes.current()
        async with self.database.sessions.begin() as session:
            run = await session.scalar(select(Run).where(Run.id == claim.internal_id,
                Run.tenant_id == claim.context.tenant_id).with_for_update())
            extension = await session.get(AgentRun, claim.internal_id)
            if run is None or extension is None or run.attempt != claim.attempt:
                return False
            if (extension.worker_attempt != claim.attempt or extension.worker_host != process.host
                    or extension.worker_pid != process.pid or extension.worker_process_started_at != process.process_started_at):
                return False
            extension.writer_stopped = True
            return True
