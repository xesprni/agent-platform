"""策略版本固定的结果目标与 Redis 字段映射；不允许用户提供命令或脚本。"""

import re
from enum import StrEnum
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from agent_platform.modules.policies.kafka_output_contracts import KafkaOutputMapping
from agent_platform.modules.policies.output_values import (
    OutputLimits as OutputLimits,
)
from agent_platform.modules.policies.output_values import (
    OutputValue as OutputValue,
)
from agent_platform.modules.policies.output_values import (
    validate_output_path as validate_output_path,
)
from agent_platform.modules.policies.output_values import (
    validate_output_template as validate_output_template,
)


class RedisDataType(StrEnum):
    """支持的 Redis 数据结构，不能配置任意 Redis 命令。"""

    STRING = "string"
    HASH = "hash"
    LIST = "list"
    SET = "set"
    ZSET = "zset"
    STREAM = "stream"


class RedisOutput(BaseModel):
    """每个事件固定一项写入，TTL 自投递意图产生起计算且补投不延长。"""

    model_config = ConfigDict(extra="forbid")
    data_type: RedisDataType = RedisDataType.STRING
    key_template: str = Field(
        default="workflow:{event.tenant_id}:{event.policy_id}:{event.run_id}", min_length=1
    )
    value: OutputValue = Field(default_factory=lambda: OutputValue(path="result"))
    fields: dict[str, OutputValue] = Field(default_factory=dict, max_length=OutputLimits.MAX_FIELDS)
    score: OutputValue | None = None
    ttl_seconds: int = Field(default=OutputLimits.DEFAULT_TTL_SECONDS, ge=1, le=31536000)

    @field_validator("key_template")
    @classmethod
    def key_format(cls, value: str) -> str:
        return validate_output_template(value)

    @model_validator(mode="after")
    def type_fields(self) -> Self:
        if self.data_type in {RedisDataType.HASH, RedisDataType.STREAM}:
            if not self.fields:
                raise ValueError("Hash/Stream 输出必须配置 fields")
            for name in self.fields:
                if not name:
                    raise ValueError("Redis 字段名不能为空")
                validate_output_template(name)
        elif self.fields:
            raise ValueError("只有 Hash/Stream 使用 fields")
        if (self.data_type == RedisDataType.ZSET) != (self.score is not None):
            raise ValueError("ZSet 必须配置 score，其他类型不能配置 score")
        return self


TerminalOutputStatus = Literal["SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"]


def default_output_statuses() -> list[TerminalOutputStatus]:
    """结果事件默认覆盖正式运行的全部终态。"""
    return ["SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"]


class ResultOutput(BaseModel):
    """输出属于策略版本；MySQL 固定写应用库，外部输出引用受管理连接修订。"""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    kind: Literal["kafka", "http", "websocket", "redis", "mysql"]
    destination_id: str | None = Field(
        default=None, min_length=1, max_length=36, exclude_if=lambda value: value is None
    )
    connection_ref: str | None = Field(default=None, min_length=1, max_length=128)
    path: str | None = Field(
        default=None, min_length=1, max_length=1024, exclude_if=lambda value: value is None
    )
    topic: str | None = Field(default=None, min_length=1, max_length=200)
    kafka: KafkaOutputMapping | None = Field(default=None, exclude_if=lambda value: value is None)
    wallet_withdraw_v1_environment: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9._-]{1,64}$", exclude_if=lambda value: value is None
    )
    redis: RedisOutput | None = None
    sources: list[Literal["UNKNOWN", "HTTP", "KAFKA", "SCHEDULE", "REPROCESS", "WEBSOCKET"]] = (
        Field(default_factory=list, max_length=6)
    )
    statuses: list[TerminalOutputStatus] = Field(
        default_factory=default_output_statuses,
        min_length=1,
        max_length=4,
    )
    timeout_seconds: int = Field(default=10, ge=1, le=120)
    max_attempts: int = Field(default=5, ge=1, le=20)
    retry_deadline_seconds: int = Field(default=86400, ge=30, le=604800)
    max_bytes: int = Field(default=1048576, ge=1024, le=16777216)

    @model_validator(mode="after")
    def target_options(self) -> Self:
        if self.destination_id is not None:
            if self.kind not in {"kafka", "http", "websocket"} or any(
                value is not None
                for value in (
                    self.connection_ref,
                    self.path,
                    self.topic,
                    self.redis,
                    self.kafka,
                    self.wallet_withdraw_v1_environment,
                )
            ):
                raise ValueError("引用独立目标时不能附带连接、地址或Topic覆盖配置")
            return self
        if self.kind in {"http", "websocket"}:
            path = self.path or "/"
            if (
                not path.startswith("/")
                or path.startswith("//")
                or any(char in path for char in "\\?#")
                or any(ord(char) < 32 for char in path)
            ):
                raise ValueError("投递路径必须是同服务的绝对路径，不含查询参数或片段")
        elif self.path is not None:
            raise ValueError("仅 HTTP/WebSocket 投递使用路径")
        if self.kafka is not None and (
            self.kind != "kafka" or self.wallet_withdraw_v1_environment is not None
        ):
            raise ValueError("通用消息映射只适用于 Kafka，一个目标只能选一种消息格式")
        if self.wallet_withdraw_v1_environment is not None and (
            self.kind != "kafka" or self.sources != ["KAFKA"]
        ):
            raise ValueError("历史订单结果只支持 Kafka 来源和 Kafka 目标")
        if self.kind == "mysql" and self.connection_ref is not None:
            raise ValueError("MySQL 结果固定保存在应用库，不能指定外部连接")
        if self.kind != "mysql" and self.connection_ref is None:
            raise ValueError("外部输出必须指定固定连接")
        if (self.kind == "kafka") != (self.topic is not None):
            raise ValueError("Kafka 必须配置 topic，其他目标不能配置 topic")
        if (self.kind == "redis") != (self.redis is not None):
            raise ValueError("Redis 必须配置 redis，其他目标不能配置 redis")
        if self.topic is not None and not re.fullmatch(r"[A-Za-z0-9._-]+", self.topic):
            raise ValueError("Kafka topic 格式无效")
        return self
