"""可选 Kafka 桥接配置；未启用时不创建 broker 连接。"""

import ssl
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_platform.shared.network import resolve_trusted_ca_file


class KafkaSettings(BaseSettings):
    """一个桥接实例绑定真实服务身份与显式场景范围，不从消息读取身份。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_KAFKA_", env_file=".env", extra="ignore")
    enabled: bool = False
    bootstrap_servers: list[str] = Field(default_factory=list)
    source_id: str = Field(default="risk-input-v1", min_length=1, max_length=80)
    consumer_group: str = Field(default="agent-platform", min_length=1, max_length=200)
    input_topic: str | None = Field(default=None, min_length=1, max_length=200)
    output_topic: str | None = Field(default=None, min_length=1, max_length=200)
    service_token: SecretStr | None = None
    allowed_scenarios: list[str] = Field(default_factory=list, max_length=100)
    publish_all_tenant_runs: bool = False
    security_protocol: Literal["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"] = "PLAINTEXT"
    sasl_mechanism: Literal["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"] = "PLAIN"
    sasl_username: str | None = None
    sasl_password: SecretStr | None = None
    ssl_ca_file: str | None = None
    trusted_ca_dir: str | None = None
    poll_timeout_ms: int = Field(default=1000, ge=100, le=10000)
    batch_size: int = Field(default=50, ge=1, le=1000)
    message_max_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    message_storage_max_bytes: int = Field(default=16777216, ge=1024, le=16777216)
    delivery_lease_seconds: int = Field(default=30, ge=10, le=300)
    request_timeout_ms: int = Field(default=10000, ge=1000, le=120000)
    result_tick_seconds: float = Field(default=1, ge=0.1, le=60)

    @model_validator(mode="after")
    def validate_enabled(self) -> "KafkaSettings":
        """缺少地址、服务身份、范围或 TLS/SASL 凭据时拒绝启动，不悄悄匿名运行。"""
        if not self.enabled:
            return self
        if (
            not self.bootstrap_servers
            or not self.service_token
            or not (self.input_topic or self.output_topic)
        ):
            raise ValueError("启用 Kafka 必须配置 broker、service_token 和至少一个 topic")
        if self.input_topic and not self.allowed_scenarios:
            raise ValueError("输入 Kafka 必须配置 allowed_scenarios")
        if self.security_protocol.startswith("SASL") and (
            not self.sasl_username or not self.sasl_password
        ):
            raise ValueError("SASL 需要显式用户名和密码")
        if self.delivery_lease_seconds * 1000 <= self.request_timeout_ms:
            raise ValueError("投递租约必须长于单次 broker 超时")
        return self

    def client_options(self) -> dict[str, object]:
        """装配 SDK 连接参数；秘密不出现在 repr、日志或业务消息中。"""
        options: dict[str, object] = {
            "bootstrap_servers": self.bootstrap_servers,
            "security_protocol": self.security_protocol,
            "request_timeout_ms": self.request_timeout_ms,
        }
        if "SSL" in self.security_protocol:
            options["ssl_context"] = ssl.create_default_context(
                cafile=resolve_trusted_ca_file(self.ssl_ca_file, self.trusted_ca_dir)
            )
        if self.security_protocol.startswith("SASL"):
            options.update(
                sasl_mechanism=self.sasl_mechanism,
                sasl_plain_username=self.sasl_username,
                sasl_plain_password=self.sasl_password.get_secret_value()
                if self.sasl_password
                else None,
            )
        return options
