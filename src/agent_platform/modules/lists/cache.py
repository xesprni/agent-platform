"""可选名单缓存；Redis 失败只降级回源，不定义权威名单状态。"""

import asyncio
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import Field, SecretStr, ValidationError
from redis.asyncio import Redis, RedisCluster
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisClusterException, RedisError

from agent_platform.bootstrap.valkey import ValkeyClusterConfig
from agent_platform.modules.lists.contracts import ListMatchResult, ListModel


class ListCacheOptions(ListModel):
    """部署层缓存选项；URL 含秘密，不进入业务正文或模型参数。"""

    enabled: bool = False
    cluster_enabled: bool = False
    url: SecretStr | None = Field(default=None, repr=False)
    max_connections: int = Field(default=10, ge=1, le=100)
    timeout_seconds: float = Field(default=0.2, gt=0, le=5)
    ttl_seconds: int = Field(default=60, ge=1, le=3600)
    max_entry_bytes: int = Field(default=32768, ge=1024, le=1048576)


class CachedMembership(ListModel):
    """缓存格式独立版本化，未知格式只按 miss 处理。"""

    cache_version: Literal[1]
    result: ListMatchResult


class MembershipCache(Protocol):
    """只接收摘要 key 和已验证结果；缓存身份由查询服务复核。"""

    async def get(self, key: str) -> ListMatchResult | None: ...

    async def put(self, key: str, result: ListMatchResult) -> None: ...

    async def close(self) -> None: ...


class NoMembershipCache:
    """关闭缓存时完整复用查询流程，不创建网络资源。"""

    async def get(self, key: str) -> ListMatchResult | None:
        """关闭时明确返回 miss。"""
        return None

    async def put(self, key: str, result: ListMatchResult) -> None:
        """关闭时不产生外部写入。"""
        return None

    async def close(self) -> None:
        """没有需要释放的缓存资源。"""
        return None


class RedisListCache:
    """按进程/事件循环复用有界客户端；任何失败不扩大到业务结果。

    部署需为缓存配置容量与可回收策略，不能复用要求 noeviction 的投递回执实例。
    本类不主动重试，超时预算包含池等待和协议调用，取消始终传播。
    """

    def __init__(self, options: ListCacheOptions) -> None:
        if not options.enabled or options.url is None:
            raise ValueError("启用名单缓存必须显式提供缓存 URL")
        self.options = options
        url = options.url.get_secret_value()
        self._budget = asyncio.Semaphore(options.max_connections)
        self.client: Redis | RedisCluster
        if options.cluster_enabled:
            ValkeyClusterConfig.validate_url(url)
            self.client = RedisCluster.from_url(
                url,
                max_connections=options.max_connections,
                socket_connect_timeout=options.timeout_seconds,
                socket_timeout=options.timeout_seconds,
                dynamic_startup_nodes=False,
                retry=Retry(NoBackoff(), 0),
            )
        else:
            self.client = Redis.from_url(
                url,
                max_connections=options.max_connections,
                socket_connect_timeout=options.timeout_seconds,
                socket_timeout=options.timeout_seconds,
            )

    async def get(self, key: str) -> ListMatchResult | None:
        """超大或损坏缓存按 miss；不输出缓存原文或 Redis 异常。"""
        try:
            async with asyncio.timeout(self.options.timeout_seconds), self._budget:
                payload = await self.client.get(key)
            if not isinstance(payload, bytes) or len(payload) > self.options.max_entry_bytes:
                return None
            return CachedMembership.model_validate_json(payload).result
        except (RedisError, RedisClusterException, TimeoutError, ValidationError, ValueError):
            return None

    async def put(self, key: str, result: ListMatchResult) -> None:
        """TTL 不越过查询时看到的成员到期边界；过期结果不进入缓存。"""
        payload = CachedMembership(cache_version=1, result=result).model_dump_json().encode()
        if len(payload) > self.options.max_entry_bytes:
            return
        ttl = float(self.options.ttl_seconds)
        if result.expires_at is not None:
            ttl = min(
                ttl, (result.expires_at - max(result.queried_at, datetime.now(UTC))).total_seconds()
            )
        milliseconds = int(ttl * 1000)
        if milliseconds <= 0:
            return
        try:
            async with asyncio.timeout(self.options.timeout_seconds), self._budget:
                await self.client.set(key, payload, px=milliseconds)
        except (RedisError, RedisClusterException, TimeoutError):
            return

    async def close(self) -> None:
        """由 Runtime 在同一事件循环排空后释放客户端。"""
        await self.client.aclose()
