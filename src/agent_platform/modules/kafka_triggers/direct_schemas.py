"""Topic 页面直接提交 Kafka 地址与认证；秘密只写入加密凭据边界。"""

from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_platform.modules.connections.schemas import CredentialInput
from agent_platform.modules.kafka_triggers.contracts import InitialPosition
from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    PreviewMessageRoute,
)
from agent_platform.modules.policies.schemas import ConnectionConfig, JsonObject


class KafkaConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bootstrap_servers: list[str] = Field(min_length=1, max_length=20)
    security_protocol: Literal["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"] = "PLAINTEXT"
    sasl_mechanism: Literal["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"] = "PLAIN"
    credential: CredentialInput | None = Field(default=None, repr=False)

    @field_validator("bootstrap_servers")
    @classmethod
    def valid_brokers(cls, values: list[str]) -> list[str]:
        result = []
        for value in values:
            address = value.strip()
            if (
                len(address) > 512
                or any(char.isspace() for char in address)
                or any(char in address for char in "/@?#%")
            ):
                raise ValueError("Kafka 地址需要 host:port，不包含协议、路径或认证信息")
            try:
                parsed = urlsplit(f"//{address}")
                if not parsed.hostname or not parsed.port or not 1 <= parsed.port <= 65535:
                    raise ValueError("missing port")
            except ValueError:
                raise ValueError("Kafka 地址需要有效的 host:port") from None
            if address not in result:
                result.append(address)
        return result

    @model_validator(mode="after")
    def valid_credentials(self) -> "KafkaConnectionInput":
        if self.credential is not None:
            if not self.security_protocol.startswith("SASL"):
                raise ValueError("只有 SASL 协议需要用户名和密码")
            if (
                not self.credential.username
                or not self.credential.password
                or self.credential.headers
            ):
                raise ValueError("SASL 需要用户名和密码，不接受 HTTP 请求头")
            self.credential.username.encode("utf-8")
            self.credential.password.encode("utf-8")
            if len(self.credential.username) > 512 or len(self.credential.password) > 4096:
                raise ValueError("认证信息超出长度限制")
        return self

    def config(self) -> ConnectionConfig:
        return ConnectionConfig(
            kafka_bootstrap_servers=self.bootstrap_servers,
            kafka_security_protocol=self.security_protocol,
            kafka_sasl_mechanism=self.sasl_mechanism,
        )


class DirectTopicCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    connection: KafkaConnectionInput
    topic: str = Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$")
    consumer_group: str = Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._-]+$")
    message_schema: JsonObject | None = None

    @field_validator("topic", "consumer_group")
    @classmethod
    def valid_names(cls, value: str) -> str:
        if value in {".", ".."}:
            raise ValueError("Topic 和消费组不能仅为点")
        return value

    @field_validator("message_schema")
    @classmethod
    def valid_schema(cls, value: JsonObject | None) -> JsonObject | None:
        return CreateKafkaTriggerCommand.valid_message_schema(value)


class CreateDirectTopicCommand(DirectTopicCommand):
    initial_position: InitialPosition
    enabled: bool = False
    routes: list[PreviewMessageRoute] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def complete_create(self) -> "CreateDirectTopicCommand":
        if (
            self.connection.security_protocol.startswith("SASL")
            and self.connection.credential is None
        ):
            raise ValueError("首次配置 SASL 必须填写用户名和密码")
        if len({route.policy_id for route in self.routes}) != len(self.routes):
            raise ValueError("同一 Topic 不能重复绑定 Workflow")
        return self


class UpdateDirectTopicCommand(DirectTopicCommand):
    expected_subscription_revision: int = Field(ge=1)
    expected_route_revision: int = Field(ge=1)
    route: PreviewMessageRoute


class DirectTopicConnectionResponse(BaseModel):
    subscription_id: str
    subscription_revision: int
    connection_id: str
    connection_revision: int
    bootstrap_servers: list[str]
    security_protocol: str
    sasl_mechanism: str
    topic: str
    consumer_group: str
    initial_position: InitialPosition
    authentication_configured: bool
    enabled_routes: int
    has_consumed: bool
