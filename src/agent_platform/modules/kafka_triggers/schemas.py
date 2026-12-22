"""Kafka 触发器公开输入和响应；身份、秘密及源坐标不接受浏览器填写。"""

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_platform.modules.kafka_triggers.contracts import ConsumerRuntimeStatus, InitialPosition
from agent_platform.modules.kafka_triggers.message_routing import MessageRoutingRule
from agent_platform.modules.policies.kafka_input_mapping import (
    KafkaInputError,
    MessageSchemaContract,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class KafkaTriggerQuery(BaseModel):
    """目录只读取有界公开元数据。"""

    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    connection_id: str | None = Field(default=None, min_length=1, max_length=36)
    topic: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$"
    )
    enabled: bool | None = None
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class CreateKafkaTriggerCommand(BaseModel):
    """新增显式绑定；首次 Topic 订阅必须选择消费起点，既有订阅不重置。"""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    connection_id: str = Field(min_length=1, max_length=36)
    connection_revision: int = Field(ge=1)
    topic: str = Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$")
    policy_id: str = Field(min_length=1, max_length=36)
    consumer_group: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$"
    )
    initial_position: InitialPosition | None = None
    enabled: bool = True
    routing_rule: MessageRoutingRule | None = None
    message_schema: JsonObject | None = None

    @field_validator("message_schema")
    @classmethod
    def valid_message_schema(cls, value: JsonObject | None) -> JsonObject | None:
        """保存前拒绝不支持的Schema，空值仅表示未配置。"""
        if value is not None:
            try:
                MessageSchemaContract.validate(value)
            except KafkaInputError as error:
                path = error.diagnostics[0].schema_path if error.diagnostics else None
                raise ValueError(f"{error.message}：{path or chr(47)}") from error
        return value

    @field_validator("name", "topic")
    @classmethod
    def valid_text(cls, value: str) -> str:
        """拒绝只有空格的名称及 Kafka 保留 Topic 名。"""
        if not value.strip() or value in {".", ".."}:
            raise ValueError("名称和 Topic 必须有效")
        return value.strip()


class UpdateKafkaTriggerCommand(BaseModel):
    """CAS 编辑公开绑定，不得改写已接收消息的匹配集合。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    connection_id: str | None = Field(default=None, min_length=1, max_length=36)
    connection_revision: int | None = Field(default=None, ge=1)
    topic: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$"
    )
    policy_id: str | None = Field(default=None, min_length=1, max_length=36)
    initial_position: InitialPosition | None = None
    routing_rule: MessageRoutingRule | None = None
    message_schema: JsonObject | None = None

    @field_validator("message_schema")
    @classmethod
    def valid_message_schema(cls, value: JsonObject | None) -> JsonObject | None:
        """显式null移除Schema；省略保持既有值。"""
        return CreateKafkaTriggerCommand.valid_message_schema(value)

    @model_validator(mode="after")
    def complete_patch(self) -> "UpdateKafkaTriggerCommand":
        """可省略字段不能显式清空；合并前拒绝无效值，避免校验异常变成内部错误。"""
        for name in self.model_fields_set - {"initial_position", "message_schema", "routing_rule"}:
            if getattr(self, name) is None:
                raise ValueError("触发器字段不能清空")
        if self.name is not None:
            self.name = CreateKafkaTriggerCommand.valid_text(self.name)
        if self.topic is not None:
            self.topic = CreateKafkaTriggerCommand.valid_text(self.topic)
        return self


class SetKafkaTriggerEnabledCommand(BaseModel):
    """启停使用期望修订，避免旧页面覆盖他人的接入决定。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    enabled: bool


class UpdateKafkaSubscriptionCommand(BaseModel):
    """全部触发器停用后可切换公开连接修订，消费组和位置保持不变。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    connection_revision: int = Field(ge=1)


class KafkaTriggerResponse(OrmResponse):
    """友好的关联名称与固定配置；不包含独立身份的凭据。"""

    id: str
    name: str
    subscription_id: str
    connection_id: str
    connection_name: str
    connection_revision: int
    topic: str
    policy_id: str
    policy_name: str
    scenario: str
    enabled: bool
    revision: int
    service_identity_id: str
    routing_rule: MessageRoutingRule | None = None
    message_schema: JsonObject | None = None
    initial_position: InitialPosition
    created_at: UtcDatetime
    consumed_messages: int = Field(default=0, ge=0)
    runtime_status: ConsumerRuntimeStatus = ConsumerRuntimeStatus.UNKNOWN


class KafkaSubscriptionResponse(OrmResponse):
    """共享订阅公开投影；位置只展示初始化分区数量。"""

    id: str
    connection_id: str
    connection_name: str
    connection_revision: int
    topic: str
    source_id: str
    consumer_group: str
    initial_position: InitialPosition
    revision: int
    initialized_partitions: int
    enabled_triggers: int
    created_at: UtcDatetime


class KafkaTriggerRevisionResponse(OrmResponse):
    """不可变公开配置历史，不根据当前名称重写旧正文。"""

    trigger_id: str
    revision: int
    definition: JsonObject
    content_digest: str
    created_at: UtcDatetime


class MessageRouteResponse(OrmResponse):
    """单策略处理事实；status 为运行接受状态，不代表 Run 终态。"""

    id: str
    message_id: str
    trigger_id: str
    trigger_name: str
    trigger_revision: int
    policy_id: str
    policy_name: str
    scenario: str
    status: str
    run_id: str | None
    error_code: str | None
    submit_attempts: int
    next_attempt_at: UtcDatetime | None
    actor_id: str
    created_at: UtcDatetime
    updated_at: UtcDatetime
    policy_version: int | None = None
    run_status: str | None = None


class CreateTopicRoutesCommand(BaseModel):
    """同一 Topic 的多条路由原子创建；同一 Workflow 的多个条件通过 ANY 合并。"""

    model_config = ConfigDict(extra="forbid")
    routes: list[CreateKafkaTriggerCommand] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def shared_topic(self) -> "CreateTopicRoutesCommand":
        first = self.routes[0]
        workflows = set()
        for route in self.routes:
            if (
                route.connection_id,
                route.connection_revision,
                route.topic,
                route.initial_position,
            ) != (
                first.connection_id,
                first.connection_revision,
                first.topic,
                first.initial_position,
            ):
                raise ValueError("批量路由必须共享同一 Topic 连接和消费起点")
            if route.policy_id in workflows:
                raise ValueError("同一 Topic 每个 Workflow 仅保留一条路由，可用 ANY 合并条件")
            workflows.add(route.policy_id)
        return self


class PreviewMessageRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    policy_id: str = Field(min_length=1, max_length=36)
    routing_rule: MessageRoutingRule | None = None


class PreviewMessageRoutesCommand(BaseModel):
    """只预览用户提交的样例，不访问历史消息，不调用 Workflow。"""

    model_config = ConfigDict(extra="forbid")
    sample: str = Field(max_length=1_048_576)
    message_schema: JsonObject | None = None
    routes: list[PreviewMessageRoute] = Field(min_length=1, max_length=100)


class MessageRoutePreviewResult(BaseModel):
    name: str
    policy_id: str
    matched: bool


class MessageRoutesPreviewResponse(BaseModel):
    valid_json: bool
    schema_valid: bool
    diagnostic: str | None = None
    routes: list[MessageRoutePreviewResult]
