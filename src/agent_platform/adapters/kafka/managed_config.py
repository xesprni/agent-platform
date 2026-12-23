"""受管理 Kafka 输入的进程预算；来源和策略均由平台触发器配置。"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ManagedKafkaSettings(BaseSettings):
    """显式启用输入进程，额度均为单进程预算，不表示 broker 物理连接数量。"""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_PLATFORM_KAFKA_INGRESS_", env_file=".env", extra="ignore", frozen=True
    )
    enabled: bool = False
    max_consumers: int = Field(default=16, ge=1, le=128)
    catalog_page_size: int = Field(default=50, ge=1, le=100)
    batch_size: int = Field(default=50, ge=1, le=1000)
    submit_batch_size: int = Field(default=50, ge=1, le=100)
    poll_timeout_ms: int = Field(default=200, ge=1, le=10000)
    reconcile_seconds: float = Field(default=5, ge=0.1, le=60)
    tick_seconds: float = Field(default=1, ge=0.05, le=60)
    time_slice_seconds: float = Field(default=30, ge=0.1, le=3600)
    stop_timeout_seconds: float = Field(default=10, ge=0.01, le=60)
    start_timeout_seconds: float = Field(default=30, ge=0.1, le=60)
    max_fetch_bytes: int = Field(default=16 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
