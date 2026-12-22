"""消费进程的短期观测；与启用配置分开，不参与接收、提交或位点裁决。"""

import logging
import time
from collections.abc import Sequence
from typing import Final
from uuid import uuid4

from redis.asyncio import Redis

from agent_platform.modules.kafka_triggers.contracts import (
    ConsumerRuntimeStatus,
    SubscriptionRuntime,
)

logger = logging.getLogger(__name__)


class KafkaConsumerHealth:
    """按租户、订阅修订隔离心跳；多副本任一新鲜健康报告即视为运行中。"""

    TTL_SECONDS: Final = 90
    MAX_REPORTS: Final = 512

    def __init__(self, redis_url: str) -> None:
        self.redis: Redis = Redis.from_url(
            redis_url, decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5
        )
        self.reporter = uuid4().hex

    @staticmethod
    def _key(tenant_id: str, subscription_id: str, revision: int) -> str:
        return f"ap:kafka:health:{tenant_id}:{subscription_id}:{revision}"

    async def report(
        self, runtime: SubscriptionRuntime, status: ConsumerRuntimeStatus | None
    ) -> None:
        """只记录有限状态；遥测故障不影响真实消费，不上传异常正文或连接信息。"""
        key = self._key(runtime.tenant_id, runtime.id, runtime.revision)
        now = time.time()
        try:
            async with self.redis.pipeline(transaction=True) as pipeline:
                pipeline.zrem(key, f"{self.reporter}:RUNNING", f"{self.reporter}:ERROR")
                pipeline.zremrangebyscore(key, "-inf", now - self.TTL_SECONDS)
                if status is not None:
                    pipeline.zadd(key, {f"{self.reporter}:{status.value}": now})
                    pipeline.expire(key, self.TTL_SECONDS)
                await pipeline.execute()
        except Exception:
            logger.debug("kafka_consumer_health_unavailable")

    async def read_many(
        self, tenant_id: str, subscriptions: Sequence[tuple[str, int]]
    ) -> dict[tuple[str, int], ConsumerRuntimeStatus]:
        """有界批量读取；缓存不可用或心跳过期统一为未上报，不猜测在线。"""
        if not subscriptions:
            return {}
        try:
            async with self.redis.pipeline(transaction=False) as pipeline:
                for identifier, revision in subscriptions:
                    pipeline.zrangebyscore(
                        self._key(tenant_id, identifier, revision),
                        time.time() - self.TTL_SECONDS,
                        "+inf",
                        start=0,
                        num=self.MAX_REPORTS,
                    )
                reports = await pipeline.execute()
            result = {}
            for key, members in zip(subscriptions, reports, strict=True):
                statuses = {member.rsplit(":", 1)[-1] for member in members}
                result[key] = (
                    ConsumerRuntimeStatus.RUNNING
                    if "RUNNING" in statuses
                    else ConsumerRuntimeStatus.ERROR
                    if "ERROR" in statuses
                    else ConsumerRuntimeStatus.UNKNOWN
                )
            return result
        except Exception:
            return {}

    async def close(self) -> None:
        await self.redis.aclose()
