"""私人会话消息的游标分页协议；展示记录独立于执行checkpoint，不改变运行状态。

无游标读取尾页，before向旧消息翻页，after顺序补齐新消息。游标只引用当前会话的
公开消息UUID，服务端从ORM读取真实排序键；每次最多读取页容量加一条，不加载全历史。
旧offset消息接口保持原契约；集成测试test_agent_message_pagination验证查询及隔离。
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from pydantic import Field, model_validator

from agent_platform.modules.policies.schemas import StrictModel


class AgentMessagePageLimits:
    """消息正文分页容量，与既有消息接口上限一致。"""

    DEFAULT_SIZE: Final = 100
    MAX_SIZE: Final = 100
    UUID_CHARACTERS: Final = 36


class AgentMessagePageQuery(StrictModel):
    """before/after互斥；无游标默认最新页，所有返回items均按创建时间及行键升序。"""

    limit: int = Field(default=AgentMessagePageLimits.DEFAULT_SIZE, ge=1, le=AgentMessagePageLimits.MAX_SIZE)
    before: str | None = Field(default=None, min_length=1, max_length=AgentMessagePageLimits.UUID_CHARACTERS,
                               description="当前会话消息UUID；读取它之前最近的一页，不含此消息")
    after: str | None = Field(default=None, min_length=1, max_length=AgentMessagePageLimits.UUID_CHARACTERS,
                              description="当前会话消息UUID；读取它之后最早的一页，不含此消息，用于补齐新消息")

    @model_validator(mode="after")
    def require_single_direction(self) -> AgentMessagePageQuery:
        """禁止同一次请求同时指定向前与向后边界，避免静默忽略游标。"""
        if self.before is not None and self.after is not None:
            raise ValueError("before与after不能同时使用")
        return self


class AgentMessageView(StrictModel):
    """持久消息的公开投影；run_id用于展示去重，不代表当前运行已完成。"""

    id: str
    run_id: str
    role: str
    content: str
    created_at: datetime


class AgentReplyPreview(StrictModel):
    """终态运行已记录的过程正文；缺少最终回复时，仅展示其公开增量。"""

    content: str
    truncated: bool


class AgentMessagePage(StrictModel):
    """有界升序消息页；total是会话消息总量，不是本页之前的消息量。"""

    items: list[AgentMessageView]
    total: int = Field(ge=0)
    has_more: bool = Field(description="无游标/before时表示还有更老消息；after时表示还有更新消息")
    before_cursor: str | None = Field(description="无游标/before且有更老消息时返回本页最早消息UUID；after模式或已到最早消息时为null")
    reply_previews: dict[str, AgentReplyPreview] = Field(default_factory=dict,
        description="本页及 after 锚点中缺少最终回复的终态运行，由运行公开 ID 索引")
