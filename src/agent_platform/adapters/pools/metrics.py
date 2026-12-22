"""连接池的有界进程指标；只记录标识和计数，不保存查询正文或凭据。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class PoolOptions(BaseSettings):
    """每进程源连接预算；AGENT_PLATFORM_POOL_ 环境配置对 API 和 Worker 同样生效。"""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_PLATFORM_POOL_", env_file=".env", extra="ignore", frozen=True
    )
    max_pools: int = Field(default=32, ge=1, le=256)
    workload_connections: dict[str, int] = Field(
        default_factory=lambda: {
            "rule.online": 40,
            "agent.analysis": 10,
            "connection.test": 5,
            "result.delivery": 20,
        }
    )
    idle_seconds: float = Field(default=300, ge=0, le=86400)
    metrics_interval_seconds: float = Field(default=30, ge=1, le=3600)
    metrics_enabled: bool = True

    @field_validator("workload_connections")
    @classmethod
    def positive_workload_limits(cls, value: dict[str, int]) -> dict[str, int]:
        """用途必须显式列出；未配置用途拒绝分配池，不能自动获得无限预算。"""
        if (
            not value
            or len(value) > 32
            or any(not name or not 1 <= limit <= 10000 for name, limit in value.items())
        ):
            raise ValueError("workload_connections 必须是最多32个用途的正整数预算")
        return value


class ProcessIdentity(BaseModel):
    """实例 ID 区分进程重启与 PID 复用；hostname 仅用于运维定位。"""

    hostname: str
    pid: int
    instance_id: str
    role: Literal["api_or_embedded", "worker"] = "api_or_embedded"


class PoolMetricsSnapshot(BaseModel):
    """计数累计到池生命周期；source 时间含 checkout/pre-ping/读取，不是纯 SQL CPU 时间。"""

    event: Literal["pool_metrics_snapshot"] = "pool_metrics_snapshot"
    collected_at: datetime
    process: ProcessIdentity
    pool_instance_id: str
    tenant_id: str
    connection_id: str
    revision: int
    workload: str
    capacity: int
    driver_checked_out: int | None = None
    driver_idle: int | None = None
    leases: int
    waiting: int
    wait_seconds: float
    pool_timeouts: int
    source_calls: int
    source_active: int
    source_seconds: float
    source_max_seconds: float
    source_errors: int
    source_cancelled: int
    draining: bool
    final: bool = False

    def emit(self) -> None:
        """JSON 放入消息正文，普通 Celery formatter 也不会丢失 logging extra。"""
        logger.info(self.model_dump_json())
