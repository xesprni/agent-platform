"""会话清理授权与冻结；删除展示/执行状态，保留统一运行和规则审核审计。"""
from datetime import UTC
from enum import StrEnum
from typing import Literal

from pydantic import Field
from sqlalchemy import select

from agent_platform.bootstrap.database import Database, database_now
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentRun, AgentThread
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.shared.contracts import DomainError


class PurgeState(StrEnum):
    """冻结不可逆；失败仍是 PURGING，后台幂等重试至墓碑态。"""

    ACTIVE = "ACTIVE"
    PURGING = "PURGING"
    PURGED = "PURGED"


class PurgePhase(StrEnum):
    """清理进度按阶段持久化，不能先删除定位 SDK 状态所需的索引。"""

    DISCOVER = "DISCOVER"
    EXTERNAL = "EXTERNAL"
    MESSAGES = "MESSAGES"
    EVENTS = "EVENTS"
    DONE = "DONE"


class PurgeTargetKind(StrEnum):
    CHECKPOINT = "CHECKPOINT"
    MEMORY = "MEMORY"


class PurgeThreadCommand(StrictModel):
    """确认仅清理会话内容，不会抹除 run 输入/结果、工具回执和审核审计。"""

    confirmed: Literal[True]
    reason: str = Field(min_length=5, max_length=2000)


class AgentThreadPurgeService:
    """请求只提交短 ORM 事务；SDK I/O 由有界后台 Worker 处理。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def request(self, thread_id: str, command: PurgeThreadCommand, actor: Actor) -> JsonObject:
        """仅所有者可冻结无活动、全部终态且已停写的会话；相同请求可安全重试。"""
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        async with self.database.sessions.begin() as session:
            thread = await session.scalar(select(AgentThread).where(AgentThread.uid == parse_public_uid(thread_id),
                AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id).with_for_update())
            if thread is None:
                raise DomainError("THREAD_NOT_FOUND", "会话不存在", 404)
            from agent_platform.modules.bots.access import require_unmanaged_thread

            await require_unmanaged_thread(session, thread.id)
            if thread.purge_state != PurgeState.ACTIVE:
                # 请求不替换原确认原因；后台任务会使用原授权持续完成已冻结清理。
                return self.describe(thread)
            if thread.active_run_id is not None:
                raise DomainError("THREAD_BUSY", "请先结束当前运行并确认执行器停止后再清理", 409)
            unsafe = await session.scalar(select(AgentRun.run_id).join(Run, Run.id == AgentRun.run_id).where(
                AgentRun.thread_id == thread.id,
                (AgentRun.writer_stopped.is_(False)) | (Run.status.not_in(TERMINAL_STATUSES))).limit(1))
            if unsafe is not None:
                raise DomainError("WRITER_NOT_STOPPED", "会话存在未结束或未确认停写的运行，禁止清理", 409)
            thread.purge_state = PurgeState.PURGING
            thread.purge_phase = PurgePhase.DISCOVER
            thread.purge_cursor = None
            thread.purge_reason = command.reason
            thread.purge_requested_at = await database_now(session)
            record_audit(session, actor, AuditEvent(action="agent.thread.purge_requested", resource_id=thread.uid,
                payload={"reason": command.reason, "retains_business_evidence": True}))
            await session.flush()
            return self.describe(thread)

    async def status(self, thread_id: str, actor: Actor) -> JsonObject:
        """冻结后专用状态入口仍可用，只展示清理进度，不返回旧消息。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            thread = await session.scalar(select(AgentThread).where(AgentThread.uid == parse_public_uid(thread_id),
                AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id))
            if thread is None:
                raise DomainError("THREAD_NOT_FOUND", "会话不存在", 404)
            return self.describe(thread)

    @staticmethod
    def describe(thread: AgentThread) -> JsonObject:
        """状态不泄漏 SDK key、清理 token 或原始内容，业务证据保留范围显式返回。"""
        return {"thread_id": thread.uid, "state": thread.purge_state, "phase": thread.purge_phase,
            "requested_at": thread.purge_requested_at.replace(tzinfo=UTC).isoformat() if thread.purge_requested_at else None,
            "completed_at": thread.purge_completed_at.replace(tzinfo=UTC).isoformat() if thread.purge_completed_at else None,
            "error_code": thread.purge_error_code, "retains_business_evidence": True}
