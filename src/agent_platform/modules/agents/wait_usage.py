"""人工等待仅由完整持久状态和审计配对证明；排队、离线时间不能混算为等待。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.database import aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.usage_contracts import HumanWaitInterval
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.models import Run, RunAttempt, RunStatus


@dataclass(frozen=True, kw_only=True)
class RecordedHumanWait:
    """完整观测的审计时间区间；None 表示证据不足，不是零等待。"""

    seconds: float | None = None
    intervals: tuple[HumanWaitInterval, ...] = ()


class AgentWaitUsage:
    """详情按需查询，最多200个attempt；达到上限或记录缺失统一unknown。"""

    MAX_ATTEMPTS: Final = 200

    @classmethod
    async def read(
        cls,
        session: AsyncSession,
        *,
        run_id: str,
        tenant_id: str,
        attempt_count: int,
        end: datetime,
    ) -> RecordedHumanWait:
        if attempt_count < 1 or attempt_count > cls.MAX_ATTEMPTS:
            return RecordedHumanWait()
        attempts = (
            await session.scalars(
                select(RunAttempt)
                .options(load_only(RunAttempt.attempt, RunAttempt.status, raiseload=True))
                .join(Run, Run.id == RunAttempt.run_id)
                .where(Run.uid == parse_public_uid(run_id), Run.tenant_id == tenant_id)
                .order_by(RunAttempt.attempt)
                .limit(cls.MAX_ATTEMPTS + 1)
            )
        ).all()
        if {item.attempt for item in attempts} != set(range(1, attempt_count + 1)):
            return RecordedHumanWait()
        waiting = {item.attempt for item in attempts if item.status == RunStatus.WAITING_APPROVAL}
        rows = (
            await session.scalars(
                select(AuditRecord)
                .where(
                    AuditRecord.tenant_id == tenant_id,
                    AuditRecord.resource_id == run_id,
                    AuditRecord.action.in_(["run.pause", "run.resume"]),
                )
                .order_by(AuditRecord.created_at, AuditRecord.id)
                .limit(cls.MAX_ATTEMPTS * 2 + 1)
            )
        ).all()
        if len(rows) > cls.MAX_ATTEMPTS * 2:
            return RecordedHumanWait()
        pairs: dict[int, dict[str, datetime]] = {}
        for row in rows:
            attempt = row.payload.get("attempt")
            if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt not in waiting:
                return RecordedHumanWait()
            pair = pairs.setdefault(attempt, {})
            if row.action in pair:
                return RecordedHumanWait()
            pair[row.action] = row.created_at
        if set(pairs) != waiting:
            return RecordedHumanWait()
        intervals: list[HumanWaitInterval] = []
        last_end: datetime | None = None
        for attempt in sorted(waiting):
            pair = pairs[attempt]
            if set(pair) != {"run.pause", "run.resume"}:
                return RecordedHumanWait()
            start, finish = pair["run.pause"], pair["run.resume"]
            if finish < start or finish > end or (last_end is not None and start < last_end):
                return RecordedHumanWait()
            last_end = finish
            intervals.append(
                HumanWaitInterval(
                    attempt=attempt,
                    started_at=aware(start),
                    finished_at=aware(finish),
                    seconds=(finish - start).total_seconds(),
                )
            )
        return RecordedHumanWait(
            seconds=sum(item.seconds for item in intervals), intervals=tuple(intervals)
        )
