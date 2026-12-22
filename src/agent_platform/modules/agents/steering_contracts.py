"""运行中纠正的公开契约；纠正文是普通用户输入，不替换固定授权或原始JSON输入。"""
from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import Field, field_validator

from agent_platform.modules.policies.schemas import StrictModel


class SteeringLimits:
    """每轮纠正有累计数量与UTF-8体积上限，避免无限运行形成无界收件箱。"""

    MAX_MESSAGES: Final = 64
    MAX_CONTENT_BYTES: Final = 8192
    MAX_TOTAL_BYTES: Final = 65536
    QUEUED_EVENT: Final = "message.steering.queued"
    APPLIED_EVENT: Final = "message.steering.applied"


class SteeringStatus(StrEnum):
    QUEUED = "queued"
    APPLIED = "applied"
    NOT_APPLIED = "not_applied"


class SteerAgentCommand(StrictModel):
    """仅提交自然语言纠正；同一运行内同键同文幂等，原文按UTF-8最多8KiB。"""

    content: str = Field(min_length=1, max_length=SteeringLimits.MAX_CONTENT_BYTES)
    idempotency_key: str = Field(min_length=1, max_length=120)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("纠正内容不能为空")
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError as error:
            raise ValueError("纠正内容包含无效Unicode") from error
        if size > SteeringLimits.MAX_CONTENT_BYTES:
            raise ValueError("纠正内容超过8192字节")
        return value


class SteeringMessageView(StrictModel):
    """applied只表示已加入持久上下文，不保证模型理解或已执行该指令。

    not_applied表示终态未获得加入确认；确认前死亡可能已写checkpoint，不能据此
    推断从未注入或自动重发。恢复仍以同一运行的SDK持久游标去重。
    """

    id: str
    run_id: str
    content: str
    status: SteeringStatus
    created_at: datetime


class SteeringMessagePage(StrictModel):
    """每轮最多64条的有界完整纠正列表，正文复用既有私人消息。"""

    items: list[SteeringMessageView]
    total: int
