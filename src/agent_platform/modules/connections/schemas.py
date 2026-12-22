"""连接输入；秘密与可导出的 config 严格分离。"""

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot


class CredentialInput(BaseModel):
    """此模型只用于写入，禁止直接用作连接 API 响应。"""

    model_config = ConfigDict(extra="forbid")
    username: str = ""
    password: str = ""
    headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("username", "password")
    @classmethod
    def reject_control_characters(cls, value: str) -> str:
        """Reject C-string and line-break controls before driver serialization."""
        if any(character in value for character in "\x00\r\n"):
            raise ValueError("凭据不能包含 NUL 或换行控制字符")
        return value


class CreateConnectionCommand(BaseModel):
    """登记固定地址、预算和凭据；模型侧不持有此能力。"""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    kind: Literal[
        "sql",
        "doris",
        "postgresql",
        "sqlserver",
        "clickhouse",
        "starrocks",
        "http",
        "redis",
        "kafka",
    ]
    config: ConnectionConfig
    credential: CredentialInput | None = None

    @model_validator(mode="after")
    def validate_config_kind(self) -> "CreateConnectionCommand":
        """输入边界拒绝给非 Doris 协议附带版本，旧 Doris 缺省仍合法。"""
        self.config.validate_kind(self.kind)
        return self


class TestConnectionDraftCommand(BaseModel):
    """仅测试未保存配置；不接受连接名称、持久秘密引用或可信身份。"""

    model_config = ConfigDict(extra="forbid")
    kind: Literal[
        "sql",
        "doris",
        "postgresql",
        "sqlserver",
        "clickhouse",
        "starrocks",
        "http",
        "redis",
        "kafka",
    ]
    config: ConnectionConfig
    credential: CredentialInput = Field(default_factory=CredentialInput, repr=False)

    @model_validator(mode="after")
    def validate_endpoint(self) -> "TestConnectionDraftCommand":
        """与登记快照共用地址、协议和预算校验，外部I/O前拒绝错误配置。"""
        self.snapshot()
        return self

    def snapshot(self) -> ConnectionSnapshot:
        """生成只在本次探测内使用的快照，不创建连接记录或秘密引用。"""
        return ConnectionSnapshot(id=new_id(), revision=1, kind=self.kind, config=self.config)


class ConnectionValidationCodes:
    """依赖现有连接类型才能判断的配置错误，由应用服务返回安全领域码。"""

    INVALID_CONFIG: Final = "CONNECTION_CONFIG_INVALID"


class ConnectionLifecycleLimits:
    """管理员一次验证的版本数及整体外部探测时间均有界。"""

    MAX_COMPATIBLE_REVISIONS: Final = 100
    PROBE_DEADLINE_SECONDS: Final = 20


class DeleteConnectionCommand(BaseModel):
    """只软删除登记，不删除历史修订；原因进入审计。"""

    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=2000)


class ReviseConnectionCommand(BaseModel):
    """修改非秘密配置必须创建新 revision，不改变历史快照。"""

    model_config = ConfigDict(extra="forbid")
    compatible_revisions: list[PositiveInt] | None = Field(default=None, max_length=100)
    expected_revision: int = Field(ge=1)
    config: ConnectionConfig
    credential: CredentialInput | None = None


class RotateCredentialCommand(BaseModel):
    """轮换秘密代次，不改变策略所固定的非秘密连接 revision。"""

    model_config = ConfigDict(extra="forbid")
    compatible_revisions: list[PositiveInt] | None = Field(default=None, max_length=100)
    expected_generation: int = Field(ge=1)
    credential: CredentialInput
