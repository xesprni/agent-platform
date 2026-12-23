"""数据库固定取数：同 run 的重试只能重用已持久消费证据。"""

from typing import Any

from sqlalchemy import select

from agent_platform.bootstrap.database import Database
from agent_platform.modules.runs.models import RunSnapshot
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size


class DbSnapshotStore:
    """每次读写都 fencing；避免旧 attempt 查询成功后污染新 attempt 的特征。"""

    def __init__(self, database: Database, claim: RunClaim, max_bytes: int = 1048576) -> None:
        self.database = database
        self.claim = claim
        self.max_bytes = max_bytes

    async def get(self, key: str) -> dict[str, Any] | None:
        """已有证据可复用；无证据返回 None，由 Runner 决定真实取数。"""
        async with self.database.sessions.begin() as session:
            await RunService.assert_fenced(session, self.claim)
            row = await session.scalar(
                select(RunSnapshot).where(
                    RunSnapshot.run_id == self.claim.internal_id, RunSnapshot.snapshot_key == key
                )
            )
            return row.payload if row else None

    async def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        """单个短事务批量读取节点证据；容量与模型步骤固定上限一致。"""
        from agent_platform.modules.runs.llm_journal import DbLlmJournal

        if len(keys) > DbLlmJournal.MAX_RECORDS:
            raise DomainError("LLM_EVIDENCE_LIMIT", "批量证据数量超过上限", 409)
        async with self.database.sessions.begin() as session:
            await RunService.assert_fenced(session, self.claim)
            rows = (await session.execute(select(RunSnapshot.snapshot_key, RunSnapshot.payload).where(
                RunSnapshot.run_id == self.claim.internal_id, RunSnapshot.snapshot_key.in_(keys)))).all()
            return {key: payload for key, payload in rows}

    async def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        """相同 key 的第一次成功写入固定，已存在不同内容直接拒绝。"""
        if len(key) > 200:
            raise DomainError("SNAPSHOT_KEY_TOO_LONG", "快照键超限")
        check_size(value, self.max_bytes)
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            existing = await session.scalar(
                select(RunSnapshot).where(
                    RunSnapshot.run_id == self.claim.internal_id, RunSnapshot.snapshot_key == key
                )
            )
            if existing:
                if existing.payload != value:
                    raise DomainError("SNAPSHOT_IMMUTABLE", "已消费的数据快照不可覆盖", 409)
                return existing.payload
            session.add(
                RunSnapshot(
                    run_id=self.claim.internal_id,
                    snapshot_key=key,
                    payload=value,
                    attempt=self.claim.attempt,
                )
            )
        return value
