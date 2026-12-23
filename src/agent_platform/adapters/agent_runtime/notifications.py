"""进程级 Redis 唤醒。频道仅携带空提示，SSE 重读 MySQL 并重新授权。

Runtime 装配客户端，Worker 提交后调用 publish，API 用 subscribe 管理单条流。
失败回退到有界轮询。验证见 tests/unit/test_backend_hot_paths.py。
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.exceptions import RedisError

from agent_platform.bootstrap.config import Settings


class AgentWakeup:
    """每个订阅最多一条连接，断线后只轮询，流关闭由外层释放。"""

    def __init__(self, source: PubSub | None) -> None:
        self.source = source

    async def wait(self, seconds: float) -> bool:
        """等待提示或退避截止。订阅确认帧不能触发忙轮询。"""
        if self.source is not None:
            try:
                async with asyncio.timeout(seconds):
                    while True:
                        event = await self.source.get_message(
                            ignore_subscribe_messages=True, timeout=None
                        )
                        if event is not None:
                            return True
            except TimeoutError:
                return False
            except (RedisError, OSError):
                self.source = None
        await asyncio.sleep(seconds)
        return False


class AgentNotifications:
    """复用 Broker 的标准 Pub/Sub，订阅容量耗尽时以定时查询代替连接等待。"""

    def __init__(self, settings: Settings) -> None:
        self.timeout = settings.agent_notify_timeout_seconds
        self.client: Redis = Redis.from_url(
            settings.redis_url,
            max_connections=settings.agent_notify_connections,
            socket_connect_timeout=self.timeout,
            socket_timeout=None,
        )

    @staticmethod
    def _channel(run_id: str) -> str:
        return f"ap:agent_run:{run_id}"

    async def publish(self, run_id: str) -> None:
        """仅发送事件存在的提示，不携带正文，错误不改变已提交事实。"""
        try:
            async with asyncio.timeout(self.timeout):
                await self.client.publish(self._channel(run_id), "1")
        except (TimeoutError, RedisError, OSError):
            return

    @asynccontextmanager
    async def subscribe(self, run_id: str) -> AsyncIterator[AgentWakeup]:
        """先订阅再查询，取消或客户端断开均归还专属连接。"""
        source = self.client.pubsub()
        try:
            try:
                async with asyncio.timeout(self.timeout):
                    await source.subscribe(self._channel(run_id))
            except (TimeoutError, RedisError, OSError):
                yield AgentWakeup(None)
            else:
                yield AgentWakeup(source)
        finally:
            await source.aclose()

    async def close(self) -> None:
        """宿主排空流后释放进程池。"""
        await self.client.aclose()
