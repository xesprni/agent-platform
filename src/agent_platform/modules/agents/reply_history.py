"""从已结束的私人会话运行读取公开过程正文，供缺少最终答复的历史轮次展示。

分页服务先校验会话所有权，再传入本页及补读锚点的运行键。本投影仅使用持久
message.delta，按事件顺序返回有界前缀，既不改写旧消息，也不参与模型上下文。
真实 MySQL 验证见 test_agent_message_pagination.py。
"""
from itertools import groupby
from typing import Final

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.agents.message_contracts import AgentReplyPreview
from agent_platform.modules.agents.models import AgentEvent, AgentMessage, AgentRun
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run


class ReplyPreviewLimits:
    """每轮预览的字符与事件预算；多取一个字符或事件辨别恰好到达上限。"""

    CHARACTERS: Final = 8192
    EVENTS: Final = 128


async def reply_previews(
    session: AsyncSession, thread_id: int, run_ids: set[int],
) -> dict[str, AgentReplyPreview]:
    """用一次 ORM 查询取本页缺少最终正文的有界增量；即使最终答复在页外亦优先。"""
    if not run_ids:
        return {}
    has_answer = select(AgentMessage.id).where(
        AgentMessage.run_id == Run.id, AgentMessage.thread_id == thread_id,
        AgentMessage.role == "assistant", AgentMessage.content.regexp_match("[^[:space:]]"),
    ).exists()
    runs = select(Run.id, Run.uid).join(AgentRun, AgentRun.run_id == Run.id).where(
        Run.id.in_(run_ids), Run.status.in_(TERMINAL_STATUSES),
        AgentRun.thread_id == thread_id, ~has_answer,
    ).subquery()
    content = AgentEvent.payload["content"].as_string()
    budget = ReplyPreviewLimits.CHARACTERS + 1
    # 相关子查询利用 (run_id, sequence) 顺序，每个运行仅取前 N+1 个有正文的增量。
    parts = select(
        AgentEvent.sequence, func.left(content, budget).label("text"),
    ).where(
        AgentEvent.run_id == runs.c.id, AgentEvent.type == "message.delta",
        func.json_type(AgentEvent.payload["content"]) == "STRING", func.char_length(content) > 0,
    ).order_by(AgentEvent.sequence).limit(ReplyPreviewLimits.EVENTS + 1).correlate(runs).lateral()
    # 用每段之前的字符数裁剪返回列，避免许多大段在传回应用后才被丢弃。
    previous_length = func.sum(func.char_length(parts.c.text)).over(
        partition_by=runs.c.id, order_by=parts.c.sequence, rows=(None, -1),
    )
    ordered = select(runs.c.uid, parts.c.sequence, parts.c.text,
        func.coalesce(previous_length, 0).label("start_at")).select_from(
            runs.join(parts, true()),
        ).subquery()
    rows = await session.execute(select(
        ordered.c.uid, func.left(ordered.c.text, budget - ordered.c.start_at).label("text"),
    ).where(ordered.c.start_at < budget).order_by(ordered.c.uid, ordered.c.sequence))
    result: dict[str, AgentReplyPreview] = {}
    for uid, records in groupby(rows, key=lambda row: row.uid):
        fragments = [record.text for record in records]
        value = "".join(fragments[:ReplyPreviewLimits.EVENTS])
        prefix = value[:ReplyPreviewLimits.CHARACTERS]
        truncated = len(fragments) > ReplyPreviewLimits.EVENTS or len(value) > ReplyPreviewLimits.CHARACTERS
        if prefix.strip() or truncated:
            result[uid] = AgentReplyPreview(content=prefix if prefix.strip() else "", truncated=truncated)
    return result
