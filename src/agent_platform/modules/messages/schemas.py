"""Kafka 消息管理的公开投影与具名操作；身份从请求上下文注入。"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_platform.modules.messages.contracts import MessageRoutingMode
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEvidence
from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class VersionMode(StrEnum):
    """重新处理显式选择原版本或当前发布版本。"""

    ORIGINAL = "ORIGINAL"
    CURRENT = "CURRENT"


class MessageQuery(BaseModel):
    """所有过滤在数据库分页前应用；时间统一要求时区。"""

    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    unclassified: bool = False
    status: str | None = Field(default=None, max_length=24)
    source_id: str | None = Field(default=None, max_length=80)
    trigger_id: str | None = Field(default=None, min_length=1, max_length=36)
    topic: str | None = Field(default=None, min_length=1, max_length=200)
    route_id: str | None = Field(default=None, min_length=1, max_length=36)
    created_from: datetime | None = None
    created_to: datetime | None = None
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @field_validator("created_from", "created_to")
    @classmethod
    def aware_time(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("筛选时间必须包含时区")
        return value

    @model_validator(mode="after")
    def valid_range(self) -> "MessageQuery":
        if self.policy_id and self.unclassified:
            raise ValueError("策略与未归类不能同时筛选")
        if self.created_from and self.created_to and self.created_from > self.created_to:
            raise ValueError("起始时间不能晚于结束时间")
        return self


class MessageResponse(OrmResponse):
    """列表不含大正文或凭据，历史未知长度不伪造为零。"""

    id: str
    source_id: str
    topic: str
    partition: int
    offset: int
    payload_digest: str
    status: str
    run_id: str | None
    error_code: str | None
    created_at: UtcDatetime
    updated_at: UtcDatetime | None
    policy_id: str | None
    policy_name: str | None = None
    scenario: str | None
    payload_size: int | None
    metadata_size: int | None
    storage_status: str
    broker_timestamp: int | None
    submit_attempts: int
    next_attempt_at: UtcDatetime | None
    routing_mode: MessageRoutingMode = MessageRoutingMode.LEGACY
    subscription_id: str | None = None
    route_count: int = 0
    accepted_routes: int = 0
    rejected_routes: int = 0
    pending_routes: int = 0


class MessageHeaderResponse(BaseModel):
    """以有序数组表示 header，null 与空字节分开。"""

    key: str
    value_base64: str | None


class MessagePayloadResponse(BaseModel):
    """仅 data.read 可读取的完整字节投影；非法 UTF8 仍有 base64。"""

    message_id: str
    storage_status: str
    value_base64: str | None
    value_text: str | None
    key_base64: str | None
    headers: list[MessageHeaderResponse]
    payload_size: int | None
    metadata_size: int | None


class MessageOperationCommand(BaseModel):
    """同一次人工确认重试必须复用幂等键；不接受身份字段。"""

    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=1, max_length=120)


class MessageReprocessCommand(MessageOperationCommand):
    """默认使用原策略；业务编号继承源，源缺失才需显式提供，不改源记录。"""

    version_mode: VersionMode = VersionMode.ORIGINAL
    business_id: BusinessId | None = None


class MessageReplayCommand(MessageOperationCommand):
    """仅回放当前消息关联运行；可显式补充缺失的源业务编号，不改源证据。"""

    source_run_id: str | None = None
    business_id: BusinessId | None = None
    candidate_change_id: str | None = None


class MessageOperationResponse(OrmResponse):
    """操作受理与运行最终状态分别展示。"""

    id: str
    message_id: str
    route_id: str | None = None
    action: str
    status: str
    run_id: str | None
    source_run_id: str | None
    actor_id: str
    version_mode: str | None
    error_code: str | None
    created_at: UtcDatetime


class MessageAttemptResponse(OrmResponse):
    """提交阶段的历史错误，不包含异常正文或原始载荷。"""

    id: str
    attempt: int
    status: str
    error_code: str | None
    input_evidence: KafkaInputEvidence | None = None
    actor_id: str
    created_at: UtcDatetime


class MessagePage[T](BaseModel):
    """应用层有界分页结果，不依赖 HTTP 路由模块。"""

    items: list[T]
    total: int


class MessageStatistics(BaseModel):
    """按当前筛选统计持久积压和已保存原文体积，不读取原文本身。"""

    total_messages: int
    stored_bytes: int
    pending_messages: int
    rejected_messages: int
    unavailable_payloads: int
    oldest_pending_at: UtcDatetime | None
    total_routes: int = 0
    pending_routes: int = 0
    rejected_routes: int = 0
