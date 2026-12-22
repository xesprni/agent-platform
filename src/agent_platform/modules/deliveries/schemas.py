"""结果投递公开协议；消息预览遵循数据读取权限，不含令牌或目标凭据。"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_platform.modules.deliveries.models import DeliveryStatus
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.read_models import UtcDatetime


class DeliverySummary(BaseModel):
    """基础状态可按read读取；有界消息预览额外要求data.read。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    run_id: str
    policy_id: str | None
    policy_version: int | None
    policy_name: str | None = None
    message_preview: str | None = None
    send_time: UtcDatetime | None = None
    output_id: str
    kind: str
    event_id: str
    status: DeliveryStatus
    attempt: int
    max_attempts: int
    error_code: str | None
    next_attempt_at: UtcDatetime
    expires_at: UtcDatetime | None
    created_at: UtcDatetime
    sent_at: UtcDatetime | None


class DeliveryDetail(DeliverySummary):
    """固定映射和事件可能含源字段，详情必须同时具有data.read。"""

    target: JsonObject
    payload: JsonObject
    payload_digest: str
    redis_command: JsonObject | None


class DeliveryAttemptResponse(BaseModel):
    """逐次安全确认信息，不返回租约令牌。"""

    model_config = ConfigDict(from_attributes=True)
    id: str
    attempt: int
    status: str
    started_at: UtcDatetime
    ended_at: UtcDatetime | None
    error_code: str | None
    receipt: JsonObject | None


class RetryDeliveryCommand(BaseModel):
    """补投命令不允许修改目标、载荷或绝对过期时间。"""

    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=500)


@dataclass(frozen=True, kw_only=True)
class DeliveryQuery:
    """服务端筛选后分页，多个筛选条件为交集。"""

    message: str | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    destination_id: str | None = None
    policy_id: str | None = None
    run_id: str | None = None
    status: DeliveryStatus | None = None
    kind: Literal["kafka", "http", "websocket", "redis", "mysql"] | None = None
    limit: int = 30
    offset: int = 0
