"""按运行读取持久调用证据或公开回复分片，复用私人会话所有权与冻结检查。

AgentEventHistory.page 在同一读取事务内校验身份、按序号和体积选页，再读取该页原始载荷。
首次从 after=0 开始，后续使用 next_after。分页只读，不订阅事件流或恢复运行。
接口与隔离边界由 test_agent_event_history 验证。
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentRun
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError


class EventHistoryLimits:
    """限制单次索引读取、通常页体积及单条大事件，避免全量反序列化。"""

    DEFAULT_SIZE: Final = 30
    MAX_SIZE: Final = 100
    PAGE_BYTES: Final = 1024 * 1024
    SINGLE_EVENT_BYTES: Final = 16 * 1024 * 1024
    # 覆盖 UUID、序号、UTC 日期、类型及 JSON 字段名的传输开销。
    ENVELOPE_BYTES: Final = 512
    REPLY_DELTA: Final = "message.delta"


class AgentEventHistoryKind(StrEnum):
    """按已持久化的事件类型区分调用证据与公开回复文本。"""

    TRACE = "trace"
    REPLY = "reply"


class AgentEventPageQuery(StrictModel):
    """从给定序号之后升序读取；0 表示从首条匹配事件开始。"""

    after: int = Field(default=0, ge=0, le=2147483647)
    limit: int = Field(
        default=EventHistoryLimits.DEFAULT_SIZE, ge=1, le=EventHistoryLimits.MAX_SIZE
    )
    kind: AgentEventHistoryKind = AgentEventHistoryKind.TRACE


class AgentHistoryEvent(StrictModel):
    """与持久 SSE 帧共享公开复合 ID、运行内序号和原始载荷。"""

    id: str
    sequence: int
    type: str
    payload: JsonObject
    created_at: datetime


class AgentEventPage(StrictModel):
    """status 为读取时运行状态，next_after 只在还有匹配事件时提供。"""

    run_id: str
    status: str
    items: list[AgentHistoryEvent]
    has_more: bool
    next_after: int | None


class AgentEventHistory:
    """只读会话所有者的持久证据。事件原有序号可跨过滤类型跳号。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def page(self, run_id: str, query: AgentEventPageQuery, actor: Actor) -> AgentEventPage:
        """读取一次有界原文页；大事件可独占一页，异常超限的载荷明确返回 413。"""
        actor.require(Permission.READ)
        run = (
            await self.session.execute(
                select(Run.id, AgentRun.thread_id, Run.status)
                .join(AgentRun, AgentRun.run_id == Run.id)
                .where(Run.uid == parse_public_uid(run_id), Run.tenant_id == actor.tenant_id)
            )
        ).one_or_none()
        if run is None:
            raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
        await ConversationService.thread_by_id(self.session, run.thread_id, actor)
        event_type = (
            AgentEvent.type == EventHistoryLimits.REPLY_DELTA
            if query.kind == AgentEventHistoryKind.REPLY
            else AgentEvent.type != EventHistoryLimits.REPLY_DELTA
        )
        candidates = (
            await self.session.execute(
                select(
                    AgentEvent.sequence,
                    func.octet_length(AgentEvent.payload).label("payload_bytes"),
                )
                .where(AgentEvent.run_id == run.id, AgentEvent.sequence > query.after, event_type)
                .order_by(AgentEvent.sequence)
                .limit(query.limit + 1)
            )
        ).all()
        sequences: list[int] = []
        page_bytes = 0
        for sequence, payload_bytes in candidates[: query.limit]:
            event_bytes = payload_bytes + EventHistoryLimits.ENVELOPE_BYTES
            if sequences and page_bytes + event_bytes > EventHistoryLimits.PAGE_BYTES:
                break
            if payload_bytes > EventHistoryLimits.SINGLE_EVENT_BYTES:
                raise DomainError(
                    "EVENT_PAYLOAD_TOO_LARGE", f"第 {sequence} 条事件超过单条历史读取上限", 413
                )
            sequences.append(sequence)
            page_bytes += event_bytes
        items: list[AgentHistoryEvent] = []
        if sequences:
            rows = (
                await self.session.scalars(
                    select(AgentEvent)
                    .where(AgentEvent.run_id == run.id, AgentEvent.sequence.in_(sequences))
                    .order_by(AgentEvent.sequence)
                )
            ).all()
            items = [
                AgentHistoryEvent(
                    id=f"{run_id}:{row.sequence}",
                    sequence=row.sequence,
                    type=row.type,
                    payload=row.payload,
                    created_at=row.created_at.replace(tzinfo=UTC),
                )
                for row in rows
            ]
        more = len(candidates) > len(sequences)
        return AgentEventPage(
            run_id=run_id,
            status=run.status,
            items=items,
            has_more=more,
            next_after=sequences[-1] if more else None,
        )
