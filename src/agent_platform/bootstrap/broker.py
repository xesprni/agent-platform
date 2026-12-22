"""Celery 任务路由与 Broker 键空间。Worker 和管理台按同一部署配置定位队列。"""

from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TaskQueue(StrEnum):
    """Worker 实际消费的三个逻辑队列，优先级分桶属于传输层细节。"""

    RULE = "rule"
    AGENT = "agent"
    CONTROL = "control"


class BrokerOptions(BaseSettings):
    """分片 Broker 的所有优先级队列共享一个槽，单节点使用原始队列键。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_WORKER_", env_file=".env", extra="ignore")
    broker_cluster_enabled: bool = False
    broker_hash_tag: str = Field(default="agent-platform", pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @property
    def key_prefix(self) -> str:
        """返回 Kombu 实际采用的全局键前缀。"""
        return f"{{{self.broker_hash_tag}}}:" if self.broker_cluster_enabled else ""
