"""摘要进度的ORM日志：复用现有事件，不新增业务状态表或改写旧事件。

每个运行/历史指纹独立计数，名额在物理请求之前原子保存；失联请求也占名额。
完整摘要经脱敏后单独保存，崩溃恢复只能复用完整摘要，不能拼接旧供应商输出。
"""

from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_runtime.context_compaction import CompactionRecord, ContextLimits
from agent_platform.adapters.agent_runtime.event_payloads import EventPayloadSnapshot
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.models import AgentEvent, AgentRun
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


class PersistentCompactionJournal:
    """只读取本次可信run的日志；所有读取/写入均复验身份与fence。"""

    REQUESTED: Final = "context.compaction.requested"
    SAVED: Final = "context.compaction.summary.saved"

    def __init__(self, database: Database, claim: RunClaim) -> None:
        self.database, self.claim = database, claim

    async def _locked(self, session: AsyncSession) -> AgentRun:
        from agent_platform.modules.bots.repository import lock_claim

        await lock_claim(session, self.claim)
        await RunService.lock_attempt(session, self.claim)
        await AgentProfileAccess.require_run(session, self.claim, database=self.database)
        row = await session.scalar(select(AgentRun).where(AgentRun.run_id == self.claim.internal_id).with_for_update())
        if row is None:
            raise DomainError("AGENT_RUN_MISSING", "Agent运行扩展不存在", 409)
        return row

    async def _record(self, session: AsyncSession, identifier: str) -> CompactionRecord:
        events = list((await session.scalars(select(AgentEvent).where(
            AgentEvent.run_id == self.claim.internal_id,
            AgentEvent.type.in_([self.REQUESTED, self.SAVED]),
            AgentEvent.payload["compaction_id"].as_string() == identifier,
        ).order_by(AgentEvent.sequence).limit(ContextLimits.MAX_SUMMARY_REQUESTS + 1))).all())
        summary = next((event.payload.get("summary") for event in events if event.type == self.SAVED), None)
        if summary is not None and not isinstance(summary, str):
            raise DomainError("AGENT_COMPACTION_STATE", "历史摘要日志不完整", 409)
        return CompactionRecord(requests=sum(event.type == self.REQUESTED for event in events), summary=summary)

    async def load(self, identifier: str) -> CompactionRecord:
        """旧无指纹的model.attempt输出不能视为完整摘要。"""
        async with self.database.sessions.begin() as session:
            await self._locked(session)
            return await self._record(session, identifier)

    async def reserve(self, identifier: str) -> int:
        """预留名额即计数；取消/超窗/服务失败均不退还，恢复不能重置上界。"""
        async with self.database.sessions.begin() as session:
            row = await self._locked(session)
            record = await self._record(session, identifier)
            if record.requests >= ContextLimits.MAX_SUMMARY_REQUESTS:
                raise DomainError("AGENT_COMPACTION_LIMIT", "此历史摘要已达到请求上界", 409)
            self._append(session, row, self.REQUESTED, {"compaction_id": identifier, "request_number": record.requests + 1})
            return record.requests + 1

    async def complete(self, identifier: str, summary: str) -> None:
        """只有完整成功结果进入缓存；同一指纹不能覆盖已有摘要。"""
        snapshot = EventPayloadSnapshot.capture(summary)
        safe = snapshot["data"]
        if snapshot["truncated"] or not isinstance(safe, str) or not safe.strip():
            raise DomainError("AGENT_CONTEXT_SUMMARY_FAILED", "摘要内容不可保存", 502)
        async with self.database.sessions.begin() as session:
            row = await self._locked(session)
            record = await self._record(session, identifier)
            if record.summary is not None:
                if record.summary != safe:
                    raise DomainError("AGENT_COMPACTION_STATE", "同一历史存在冲突摘要", 409)
                return
            if record.requests == 0:
                raise DomainError("AGENT_COMPACTION_STATE", "摘要缺少预留请求", 409)
            self._append(session, row, self.SAVED, {"compaction_id": identifier, "summary": safe})

    @staticmethod
    def _append(session: AsyncSession, row: AgentRun, kind: str, payload: JsonObject) -> None:
        row.event_sequence += 1
        session.add(AgentEvent(run_id=row.run_id, sequence=row.event_sequence, type=kind, payload=payload))
