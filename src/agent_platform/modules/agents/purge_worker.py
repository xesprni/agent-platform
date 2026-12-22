"""可续作的协调清理状态机；短 ORM 事务与 SDK I/O 分离，所有步骤幂等。"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from pydantic import Field
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PurgeAgentStateCommand,
)
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import (
    AgentEvent,
    AgentMessage,
    AgentProfile,
    AgentRun,
    AgentThread,
    AgentThreadPurgeTarget,
)
from agent_platform.modules.agents.purge import PurgePhase, PurgeState, PurgeTargetKind
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.schemas import StrictModel
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

logger = logging.getLogger(__name__)


class PurgeWorkerOptions(StrictModel):
    """每次 control tick 的总时限最多十秒；SDK 删除超时后只允许幂等重试。"""

    discovery_batch_size: int = Field(default=20, ge=1, le=100)
    sdk_batch_size: int = Field(default=20, ge=1, le=100)
    projection_batch_size: int = Field(default=200, ge=1, le=1000)
    sweep_timeout_seconds: float = Field(default=10, ge=1, le=10)
    io_timeout_seconds: float = Field(default=8, ge=0.1, le=10)
    claim_lease_seconds: int = Field(default=30, ge=15, le=300)
    retry_delay_seconds: int = Field(default=5, ge=1, le=300)


@dataclass(frozen=True, kw_only=True)
class PurgeClaim:
    """来自冻结 thread 的可信定位；不接受调用者指定 SDK namespace。"""

    thread_id: str
    internal_id: int
    tenant_id: str
    actor_id: str
    profile_id: str
    token: str
    phase: str


class AgentThreadPurgeWorker:
    """租约只用于重复清理排他，不用于接管 Agent 写入者。

    冻结后禁止新写入，旧写入者在请求前已确认停止，因此 SDK 超时后的重复删除
    安全。token CAS 阻止旧清理任务推进新领取者的游标；不持数据库锁等待 SDK。
    """

    def __init__(self, database: Database, persistence: AgentPersistenceFactory,
                 options: PurgeWorkerOptions | None = None) -> None:
        self.database, self.persistence = database, persistence
        self.options = options or PurgeWorkerOptions()

    async def sweep(self, limit: int = 5) -> int:
        """最多处理 limit 个会话的一批，整个 tick 有总时限；失败继续保留冻结状态。"""
        processed = 0
        try:
            async with asyncio.timeout(self.options.sweep_timeout_seconds):
                async with self.database.sessions() as session:
                    now = await database_now(session)
                    identifiers = (await session.scalars(select(AgentThread.id).where(
                        AgentThread.purge_state == PurgeState.PURGING,
                        or_(AgentThread.purge_lease_until.is_(None), AgentThread.purge_lease_until <= now))
                        .order_by(AgentThread.purge_requested_at, AgentThread.id).limit(max(1, min(limit, 20))))).all()
                for thread_id in identifiers:
                    processed += int(await self._process_by_id(thread_id))
        except TimeoutError:
            logger.warning("会话清理达到单次控制时限，后续 tick 继续")
        return processed

    async def process(self, thread_id: str) -> bool:
        """领取一个阶段批次；被其他清理进程占用时不等待其 SDK 操作。"""
        async with self.database.sessions() as session:
            identifier = await session.scalar(select(AgentThread.id).where(AgentThread.uid == parse_public_uid(thread_id)))
        return await self._process_by_id(identifier) if identifier is not None else False

    async def _process_by_id(self, thread_id: int) -> bool:
        """后台扫描已持有数字身份，不重新执行公开UID解析。"""
        claim = await self._claim(thread_id)
        if claim is None:
            return False
        try:
            if claim.phase == PurgePhase.EXTERNAL:
                await self._external(claim)
            else:
                async with self.database.sessions.begin() as session:
                    thread = await self._owned(session, claim)
                    if claim.phase == PurgePhase.DISCOVER:
                        await self._discover(session, thread)
                    elif claim.phase in {PurgePhase.MESSAGES, PurgePhase.EVENTS}:
                        await self._projection(session, thread, claim)
                    else:
                        raise DomainError("THREAD_PURGE_PHASE_INVALID", "会话清理阶段无效", 409)
                    self._release(thread)
        except asyncio.CancelledError:
            await self._failed(claim)
            raise
        except Exception as error:
            logger.warning("会话清理批次失败 thread_id=%s exception_type=%s", thread_id, type(error).__name__)
            await self._failed(claim)
        return True

    async def _claim(self, thread_id: int) -> PurgeClaim | None:
        async with self.database.sessions.begin() as session:
            now = await database_now(session)
            thread = await session.scalar(select(AgentThread).where(AgentThread.id == thread_id,
                AgentThread.purge_state == PurgeState.PURGING,
                or_(AgentThread.purge_lease_until.is_(None), AgentThread.purge_lease_until <= now))
                .with_for_update(skip_locked=True))
            if thread is None:
                return None
            token = new_id()
            thread.purge_claim_token = token
            thread.purge_lease_until = now + timedelta(seconds=self.options.claim_lease_seconds)
            actor_uid = await session.scalar(select(Identity.uid).where(Identity.id == thread.actor_id))
            profile_uid = await session.scalar(select(AgentProfile.uid).where(AgentProfile.id == thread.profile_id))
            if actor_uid is None or profile_uid is None:
                raise DomainError("THREAD_PURGE_IDENTITY_INVALID", "清理父引用缺失", 409)
            return PurgeClaim(thread_id=thread.uid, internal_id=thread.id, tenant_id=thread.tenant_id, actor_id=actor_uid,
                profile_id=profile_uid, token=token, phase=thread.purge_phase or "")

    @staticmethod
    async def _owned(session: AsyncSession, claim: PurgeClaim) -> AgentThread:
        thread = await session.scalar(select(AgentThread).where(AgentThread.id == claim.internal_id,
            AgentThread.purge_state == PurgeState.PURGING, AgentThread.purge_claim_token == claim.token).with_for_update())
        if thread is None:
            raise DomainError("STALE_PURGE_CLAIM", "清理批次已由其他进程处理", 409)
        return thread

    @staticmethod
    def _release(thread: AgentThread) -> None:
        thread.purge_claim_token = None
        thread.purge_lease_until = None
        thread.purge_error_code = None

    async def _failed(self, claim: PurgeClaim) -> None:
        async with self.database.sessions.begin() as session:
            thread = await session.scalar(select(AgentThread).where(AgentThread.id == claim.internal_id,
                AgentThread.purge_state == PurgeState.PURGING, AgentThread.purge_claim_token == claim.token).with_for_update())
            if thread is not None:
                thread.purge_claim_token = None
                thread.purge_error_code = "THREAD_PURGE_FAILED"
                thread.purge_lease_until = await database_now(session) + timedelta(seconds=self.options.retry_delay_seconds)

    async def _discover(self, session: AsyncSession, thread: AgentThread) -> None:
        """投影必要字段，分批扫描；SDK 目标唯一键实现跨批去重，不扫描整份运行快照。"""
        query = select(AgentRun.run_id, Run.uid, AgentRun.checkpoint_id,
            Run.bundle["config"]["memory"]["enabled"].as_boolean()).join(Run, Run.id == AgentRun.run_id).where(
            AgentRun.thread_id == thread.id, Run.tenant_id == thread.tenant_id)
        if thread.purge_cursor:
            query = query.where(AgentRun.run_id > thread.purge_cursor)
        rows = (await session.execute(query.order_by(AgentRun.run_id).limit(self.options.discovery_batch_size))).all()
        targets: set[tuple[str, str]] = set()
        actor_uid = await session.scalar(select(Identity.uid).where(Identity.id == thread.actor_id))
        for _run_id, run_uid, checkpoint_id, memory_enabled in rows:
            # generation=0 兼容早期尚无 checkpoint_id 的记录；非零 generation 运行已固定 key。
            checkpoint = checkpoint_id or digest({"tenant": thread.tenant_id, "actor": actor_uid,
                "thread": thread.uid if memory_enabled is not False else run_uid})
            targets.add((PurgeTargetKind.CHECKPOINT, checkpoint))
            targets.add((PurgeTargetKind.MEMORY, run_uid))
        if targets:
            existing = set((await session.execute(select(AgentThreadPurgeTarget.kind, AgentThreadPurgeTarget.target_key)
                .where(AgentThreadPurgeTarget.thread_id == thread.id,
                       AgentThreadPurgeTarget.target_key.in_([key for _, key in targets])))).all())
            session.add_all(AgentThreadPurgeTarget(thread_id=thread.id, kind=kind, target_key=key)
                for kind, key in targets - existing)
            thread.purge_cursor = rows[-1][0]
        if len(rows) < self.options.discovery_batch_size:
            thread.purge_phase = PurgePhase.EXTERNAL
            thread.purge_cursor = None

    async def _external(self, claim: PurgeClaim) -> None:
        """清单在冻结期间不再增长；SDK 部分成功也先保留清单，重试可重复删除。"""
        async with self.database.sessions() as session:
            targets = (await session.scalars(select(AgentThreadPurgeTarget).where(
                AgentThreadPurgeTarget.thread_id == claim.internal_id)
                .limit(self.options.sdk_batch_size))).all()
        if targets:
            command = PurgeAgentStateCommand(
                checkpoint_ids=tuple(target.target_key for target in targets if target.kind == PurgeTargetKind.CHECKPOINT),
                memory_namespace=("agent_memory", claim.tenant_id, claim.profile_id, claim.actor_id),
                memory_keys=tuple(target.target_key for target in targets if target.kind == PurgeTargetKind.MEMORY))
            async with asyncio.timeout(self.options.io_timeout_seconds):
                await self.persistence.purge_thread_state(command)
        async with self.database.sessions.begin() as session:
            thread = await self._owned(session, claim)
            if targets:
                await session.execute(delete(AgentThreadPurgeTarget).where(
                    AgentThreadPurgeTarget.id.in_([target.id for target in targets])))
            if len(targets) < self.options.sdk_batch_size:
                thread.purge_phase = PurgePhase.MESSAGES
            self._release(thread)

    async def _projection(self, session: AsyncSession, thread: AgentThread, claim: PurgeClaim) -> None:
        """每批只删除有限 ID；不删除 Run、工具回执、规则版本、审核或审计。"""
        if claim.phase == PurgePhase.MESSAGES:
            identifiers = (await session.scalars(select(AgentMessage.id).where(AgentMessage.thread_id == thread.id)
                .order_by(AgentMessage.id).limit(self.options.projection_batch_size))).all()
            if identifiers:
                await session.execute(delete(AgentMessage).where(AgentMessage.id.in_(identifiers)))
            if len(identifiers) < self.options.projection_batch_size:
                thread.purge_phase = PurgePhase.EVENTS
        else:
            identifiers = (await session.scalars(select(AgentEvent.id).join(AgentRun, AgentRun.run_id == AgentEvent.run_id)
                .where(AgentRun.thread_id == thread.id).limit(self.options.projection_batch_size))).all()
            if identifiers:
                await session.execute(delete(AgentEvent).where(AgentEvent.id.in_(identifiers)))
            if len(identifiers) < self.options.projection_batch_size:
                thread.purge_phase = PurgePhase.DONE
                thread.purge_state = PurgeState.PURGED
                thread.title = "已清理会话"
                thread.purge_completed_at = await database_now(session)
                actor = Actor(id=claim.actor_id, internal_id=thread.actor_id, tenant_id=thread.tenant_id, username="thread-owner", permissions=frozenset())
                record_audit(session, actor, AuditEvent(action="agent.thread.purged", resource_id=thread.uid,
                    payload={"retains_business_evidence": True}))
