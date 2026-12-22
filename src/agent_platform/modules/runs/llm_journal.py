"""LLM 节点逐步骤不可变日志；用既有 RunSnapshot 和父 run 锁原子预留。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.modules.policies.llm.contracts import LlmLimits, PolicyLlmConfig
from agent_platform.modules.runs.models import RunSnapshot
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JsonObject

if TYPE_CHECKING:
    from agent_platform.modules.policies.llm.access import PolicyNodeAccess


@dataclass(frozen=True, kw_only=True)
class StepReservation:
    """completed 非空表示重读既有事实；owner 只交给本次获得发送权的协程。"""

    key: str
    owner: str | None
    completed: JsonObject | None


class DbLlmJournal:
    """每次操作单独短事务；任何外部 I/O 必须在事务退出后进行。"""

    MAX_RECORDS = (LlmLimits.MAX_MODEL_CALLS + LlmLimits.MAX_TOOL_CALLS) * 3 + 4

    def __init__(self, database: Database, claim: RunClaim, access: "PolicyNodeAccess", prefix: str) -> None:
        self.database, self.claim, self.access, self.prefix = database, claim, access, prefix
        self.config = access.config

    async def _authorize(self, session: AsyncSession) -> None:
        await RunService.fenced(session, self.claim)
        await self.access.authorize(session, self.claim)

    @classmethod
    async def _records(cls, session: AsyncSession, claim: RunClaim, prefix: str) -> dict[str, JsonObject]:
        """单次有界前缀查询，避免逐步骤 N+1 以及无界历史装载。"""
        rows = (await session.execute(select(RunSnapshot.snapshot_key, RunSnapshot.payload).where(
            RunSnapshot.run_id == claim.internal_id, RunSnapshot.snapshot_key.startswith(prefix, autoescape=True)
        ).limit(cls.MAX_RECORDS + 1))).all()
        if len(rows) > cls.MAX_RECORDS:
            raise DomainError("LLM_EVIDENCE_LIMIT", "节点执行证据数量超过上限", 409)
        result = {key: TypeAdapter(JsonObject).validate_python(payload) for key, payload in rows}
        check_size(result, LlmLimits.MAX_EVIDENCE_BYTES)
        return result

    async def start(self) -> str:
        """首次记录绝对节点截止时间，恢复不重置时间窗口。"""
        async with self.database.sessions.begin() as session:
            await self._authorize(session)
            key = self.prefix + "start"
            row = await session.scalar(select(RunSnapshot).where(RunSnapshot.run_id == self.claim.internal_id, RunSnapshot.snapshot_key == key))
            if row is not None:
                value = row.payload.get("deadline")
                if not isinstance(value, str) or row.payload.get("config_digest") != digest(self.config.model_dump(mode="json")):
                    raise DomainError("LLM_EVIDENCE_MISMATCH", "节点截止时间证据无效", 409)
                return value
            now = aware(await database_now(session))
            deadline = now + timedelta(seconds=self.config.timeout_seconds)
            if self.claim.context.deadline is not None:
                deadline = min(deadline, self.claim.context.deadline)
            value = deadline.isoformat()
            session.add(RunSnapshot(run_id=self.claim.internal_id, snapshot_key=key, attempt=self.claim.attempt,
                payload={"deadline": value, "config_digest": digest(self.config.model_dump(mode="json"))}))
            return value

    @staticmethod
    def _budget(records: dict[str, JsonObject], config: PolicyLlmConfig, *, model: int = 0, tool: int = 0, tokens: int = 0) -> None:
        models, tools, used = model, tool, tokens
        for key, entry in records.items():
            if key.endswith(":pending"):
                models += int(entry.get("kind") == "model")
                tools += int(entry.get("kind") in {"tool", "skill"})
                reserved = entry.get("tokens", 0)
                complete = records.get(key.removesuffix(":pending") + ":done")
                actual = complete.get("total_tokens") if complete else None
                used += actual if type(actual) is int else (reserved if type(reserved) is int else 0)
            elif ":child:" in key:
                for name, target in (("model_calls", "model"), ("tool_calls", "tool"), ("tokens", "tokens")):
                    amount = entry.get(name, 0)
                    if type(amount) is not int:
                        raise DomainError("LLM_EVIDENCE_MISMATCH", "子运行预算证据无效", 409)
                    if target == "model":
                        models += amount
                    elif target == "tool":
                        tools += amount
                    else:
                        used += amount
        if models > config.max_model_calls or tools > config.max_tool_calls or used > config.max_tokens:
            raise DomainError("LLM_BUDGET_EXCEEDED", "节点模型、工具或 token 预算不足", 409)

    async def reserve(self, kind: str, index: int, payload: JsonObject, *, tokens: int = 0) -> StepReservation:
        """锁内唯一发送权；已有未完成请求即未知，绝不返回新的发送权。"""
        check_size(payload, LlmLimits.MAX_BYTES)
        key = f"{self.prefix}{kind}:{index}"
        async with self.database.sessions.begin() as session:
            await self._authorize(session)
            records = await self._records(session, self.claim, self.prefix)
            pending = records.get(key + ":pending")
            complete = records.get(key + ":done")
            fingerprint = digest(payload)
            if pending is not None:
                if pending.get("input_digest") != fingerprint:
                    raise DomainError("LLM_EVIDENCE_MISMATCH", "恢复步骤的输入与固定请求不同", 409)
                if complete is not None:
                    self._budget(records, self.config)
                    return StepReservation(key=key, owner=None, completed=complete)
                raise DomainError("LLM_OUTCOME_UNKNOWN", "节点已有未确认请求，禁止自动重发", 409)
            if complete is not None:
                raise DomainError("LLM_EVIDENCE_MISMATCH", "步骤完成记录缺少原预留", 409)
            start = records.get(self.prefix + "start", {})
            deadline = start.get("deadline")
            if not isinstance(deadline, str) or aware(await database_now(session)) >= datetime.fromisoformat(deadline):
                raise DomainError("DEADLINE_EXCEEDED", "节点固定期限已耗尽", 408)
            self._budget(records, self.config, model=int(kind == "model"), tool=int(kind != "model"), tokens=tokens)
            owner = str(uuid4())
            session.add(RunSnapshot(run_id=self.claim.internal_id, snapshot_key=key + ":pending", attempt=self.claim.attempt,
                payload={"kind": kind, "index": index, "owner": owner, "tokens": tokens,
                    "input_digest": fingerprint, "input": payload, "started_at": aware(await database_now(session)).isoformat()}))
            return StepReservation(key=key, owner=owner, completed=None)

    async def complete(self, reservation: StepReservation, result: JsonObject) -> JsonObject:
        """只有本次发送者能结算；结果和用量不可覆盖，写失败仍保留未知预留。"""
        check_size(result, LlmLimits.MAX_BYTES)
        async with self.database.sessions.begin() as session:
            await self._authorize(session)
            records = await self._records(session, self.claim, self.prefix)
            pending = records.get(reservation.key + ":pending")
            if pending is None or reservation.owner is None or pending.get("owner") != reservation.owner:
                raise DomainError("LLM_RESERVATION_CONFLICT", "模型或工具完成记录没有有效发送权", 409)
            previous = records.get(reservation.key + ":done")
            if previous is not None:
                if previous != result:
                    raise DomainError("SNAPSHOT_IMMUTABLE", "已固定的节点步骤不可覆盖", 409)
                return previous
            session.add(RunSnapshot(run_id=self.claim.internal_id, snapshot_key=reservation.key + ":done",
                attempt=self.claim.attempt, payload=result))
        async with self.database.sessions.begin() as session:
            await self._authorize(session)
            row = await session.scalar(select(RunSnapshot).where(RunSnapshot.run_id == self.claim.internal_id,
                RunSnapshot.snapshot_key == reservation.key + ":done"))
            if row is None:
                raise DomainError("SNAPSHOT_NOT_PERSISTED", "节点步骤结果未持久化", 409)
            self._budget(await self._records(session, self.claim, self.prefix), self.config)
            return TypeAdapter(JsonObject).validate_python(row.payload)

    async def manifest(self) -> JsonObject:
        """最终结果引用完整步骤摘要；缺任一步完成记录都不能声称成功。"""
        async with self.database.sessions.begin() as session:
            await self._authorize(session)
            records = await self._records(session, self.claim, self.prefix)
            self._budget(records, self.config)
            if any(key.endswith(":pending") and key.removesuffix(":pending") + ":done" not in records for key in records):
                raise DomainError("LLM_OUTCOME_UNKNOWN", "节点有未完成的调用事实", 409)
            return {key: digest(value) for key, value in records.items() if not key.endswith(":final")}

    @classmethod
    async def reserve_child(cls, session: AsyncSession, claim: RunClaim, prefix: str,
                            config: PolicyLlmConfig, child_uid: str, allocation: JsonObject) -> None:
        """父工具已持有fence锁；按子图声明的完整上界计入父节点，不做乐观退款。"""
        records = await cls._records(session, claim, prefix)
        key = prefix + "child:" + child_uid
        if key in records:
            if records[key] != allocation:
                raise DomainError("LLM_EVIDENCE_MISMATCH", "子运行预算与原记录不一致", 409)
            return
        cls._budget({**records, key: allocation}, config)
        session.add(RunSnapshot(run_id=claim.internal_id, snapshot_key=key, attempt=claim.attempt, payload=allocation))
