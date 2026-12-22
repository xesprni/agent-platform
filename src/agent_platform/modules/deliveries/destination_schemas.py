"""独立目标公开协议；连接认证只作为写入字段，不进入公开配置。"""

from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_platform.modules.kafka_triggers.direct_schemas import KafkaConnectionInput
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.read_models import UtcDatetime

DestinationKind = Literal["kafka", "http", "websocket"]


class DestinationAuth(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["none", "basic", "bearer", "header"]
    username: str = Field(default="", max_length=512, repr=False)
    password: str = Field(default="", max_length=4096, repr=False)
    token: str = Field(default="", max_length=4096, repr=False)
    header_name: str = Field(
        default="X-API-Key", max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$"
    )

    @model_validator(mode="after")
    def credentials(self) -> "DestinationAuth":
        for value in (self.username, self.password, self.token):
            value.encode("utf-8")
            if "\r" in value or "\n" in value:
                raise ValueError("认证信息不能包含换行")
        if self.mode == "basic" and (not self.username or not self.password):
            raise ValueError("Basic认证需要用户名和密码")
        if self.mode in {"bearer", "header"} and not self.token:
            raise ValueError("请填写认证令牌")
        if self.mode == "header" and (
            self.header_name.lower()
            in {
                "host",
                "connection",
                "upgrade",
                "content-length",
                "idempotency-key",
                "x-event-id",
            }
            or self.header_name.lower().startswith("sec-websocket-")
        ):
            raise ValueError("认证请求头不能覆盖协议或事件身份")
        return self


class DestinationConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: DestinationKind
    kafka: KafkaConnectionInput | None = None
    topic: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9._-]+$")
    url: str | None = Field(default=None, max_length=2048)
    auth: DestinationAuth | None = Field(default=None, repr=False)
    timeout_seconds: int = Field(default=10, ge=1, le=120)
    max_attempts: int = Field(default=5, ge=1, le=20)
    retry_deadline_seconds: int = Field(default=86400, ge=30, le=604800)
    max_bytes: int = Field(default=1048576, ge=1024, le=16777216)

    @model_validator(mode="after")
    def protocol(self) -> "DestinationConfiguration":
        if self.kind == "kafka":
            if (
                self.kafka is None
                or not self.topic
                or self.topic in {".", ".."}
                or self.url
                or self.auth
            ):
                raise ValueError("Kafka需要Broker与Topic，不接受URL或HTTP认证")
        else:
            if self.kafka is not None or self.topic is not None or not self.url:
                raise ValueError("HTTP/WebSocket需要完整目标地址")
            parsed = urlsplit(self.url)
            schemes = {"http", "https"} if self.kind == "http" else {"ws", "wss"}
            if (
                parsed.scheme not in schemes
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or any(char.isspace() or ord(char) < 32 for char in self.url)
            ):
                raise ValueError("目标地址协议不正确，不可包含认证信息、查询或片段")
            _ = parsed.port
            self.url.encode("utf-8")
            from agent_platform.modules.policies.output_contracts import ResultOutput

            ResultOutput(
                id="validate", kind=self.kind, connection_ref="target", path=parsed.path or "/"
            )
        return self


class CreateDestinationCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True
    configuration: DestinationConfiguration

    @field_validator("name", "description")
    @classmethod
    def text(cls, value: str) -> str:
        value.encode("utf-8")
        return value.strip()

    @model_validator(mode="after")
    def nonempty_name(self) -> "CreateDestinationCommand":
        if not self.name:
            raise ValueError("请填写目标名称")
        return self


class UpdateDestinationCommand(CreateDestinationCommand):
    expected_revision: int = Field(ge=1)


class DestinationStateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    enabled: bool


class DestinationDeleteCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)


class DestinationResponse(BaseModel):
    id: str
    name: str
    description: str
    kind: DestinationKind
    enabled: bool
    revision: int
    active_version: int
    configuration: JsonObject
    authentication_configured: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime
    deleted_at: UtcDatetime | None


class DestinationHistoryQuery(BaseModel):
    """目标操作日志的有界只读查询。"""

    identifier: str
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class DestinationHistoryEntry(BaseModel):
    """只投影审计身份名称与公开操作信息，时间明确规范为 UTC。"""

    id: str
    actor: str | None
    action: str
    created_at: UtcDatetime
    payload: JsonObject


class DestinationHistoryPage(BaseModel):
    items: list[DestinationHistoryEntry]
    total: int
