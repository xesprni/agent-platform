"""Kafka 客户端出站边界：保留 TLS 主机名并校验全部 bootstrap 与元数据 broker。"""

from __future__ import annotations

import asyncio
import collections
from collections.abc import Iterable
from typing import Any

from aiokafka.client import AIOKafkaClient

from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import (
    ensure_scoped_dns_guard,
    outbound_dns_policy,
    validate_resolved_host,
)


class PinnedKafkaClient(AIOKafkaClient):
    """在每次拨号与元数据刷新时校验 Kafka broker，同时保留原始域名用于 TLS SNI。

    Kafka bootstrap 仅是第一跳，集群元数据（含领导者切换、重连和组协调器）
    可返回任意新主机名。本子类在 bootstrap、_get_conn 与 _metadata_update 中
    全部执行出站 SSRF 校验，并通过上下文作用域的 ``outbound_dns_policy`` 拦截
    实际套接字解析，既不改写 ``broker.host`` 破坏 TLS 证书主机名校验，也不干扰
    同一事件循环上的平台数据库等内部连接。
    """

    __slots__ = ()

    @staticmethod
    def _consume_future_exception(future: asyncio.Future[Any]) -> None:
        """避免周期性后台刷新失败且无调用方等待时触发未检索异常告警。"""
        if not future.cancelled():
            future.exception()

    @staticmethod
    def _snapshot_cluster(cluster_metadata: Any) -> dict[str, Any]:
        lock = getattr(cluster_metadata, "_lock", None)
        if lock is not None:
            lock.acquire()
        try:
            return {
                "_brokers": dict(getattr(cluster_metadata, "_brokers", {})),
                "controller": getattr(cluster_metadata, "controller", None),
                "_partitions": {
                    topic: dict(parts)
                    for topic, parts in getattr(cluster_metadata, "_partitions", {}).items()
                },
                "_broker_partitions": collections.defaultdict(
                    set,
                    {
                        broker_id: set(parts)
                        for broker_id, parts in getattr(
                            cluster_metadata, "_broker_partitions", {}
                        ).items()
                    },
                ),
                "unauthorized_topics": set(getattr(cluster_metadata, "unauthorized_topics", set())),
                "internal_topics": set(getattr(cluster_metadata, "internal_topics", set())),
                "_last_refresh_ms": getattr(cluster_metadata, "_last_refresh_ms", 0),
                "_last_successful_refresh_ms": getattr(
                    cluster_metadata, "_last_successful_refresh_ms", 0
                ),
                "_need_update": getattr(cluster_metadata, "_need_update", False),
            }
        finally:
            if lock is not None:
                lock.release()

    @staticmethod
    def _restore_cluster(cluster_metadata: Any, snapshot: dict[str, Any]) -> None:
        lock = getattr(cluster_metadata, "_lock", None)
        if lock is not None:
            lock.acquire()
        try:
            for attr, value in snapshot.items():
                if hasattr(cluster_metadata, attr):
                    setattr(cluster_metadata, attr, value)
        finally:
            if lock is not None:
                lock.release()

    async def _validate_broker(self, broker: Any) -> None:
        if broker is None:
            return
        try:
            port = int(broker.port)
        except (TypeError, ValueError) as error:
            raise DomainError("INVALID_ENDPOINT", "Kafka broker 端口无效", 422) from error
        if not 1 <= port <= 65535:
            raise DomainError("INVALID_ENDPOINT", "Kafka broker 端口超出范围", 422)
        await validate_resolved_host(
            str(broker.host),
            port,
            allowlist=self.allowed_hosts,
        )

    async def _pin_broker(self, node_id: int | str) -> None:
        broker = self.cluster.broker_metadata(node_id)
        await self._validate_broker(broker)

    async def _validate_cluster_brokers(self, cluster_metadata: Any) -> None:
        for broker in tuple(cluster_metadata.brokers()):
            await self._validate_broker(broker)

    async def bootstrap(self) -> None:
        for host, port, _ in self.hosts:
            await validate_resolved_host(str(host), int(port), allowlist=self.allowed_hosts)
        snapshot = self._snapshot_cluster(self.cluster)
        with outbound_dns_policy(self.allowed_hosts):
            await super().bootstrap()
        try:
            await self._validate_cluster_brokers(self.cluster)
        except BaseException:
            self._restore_cluster(self.cluster, snapshot)
            await self.close()
            raise

    async def _get_conn(self, node_id: Any, *, group: Any = None, no_hint: bool = False) -> Any:
        await self._pin_broker(node_id)
        with outbound_dns_policy(self.allowed_hosts):
            if group is None:
                return await super()._get_conn(node_id, no_hint=no_hint)
            return await super()._get_conn(node_id, group=group, no_hint=no_hint)

    async def _md_synchronizer(self) -> None:
        """后台元数据刷新循环：拒绝恶意 broker 时将错误传递给等待方而不退出任务。"""
        client: Any = self
        while True:
            await asyncio.wait(
                [client._md_update_waiter],
                timeout=client._metadata_max_age_ms / 1000,
            )
            topics = client._topics
            if client._md_update_fut is None:
                client._md_update_fut = client._loop.create_future()
            try:
                ret = await self._metadata_update(client.cluster, topics)
            except Exception as error:
                client._md_update_waiter = client._loop.create_future()
                fut = client._md_update_fut
                client._md_update_fut = None
                if fut is not None and not fut.done():
                    fut.set_exception(error)
                    fut.add_done_callback(self._consume_future_exception)
                continue
            # If list of topics changed during metadata update we must update
            # it again right away.
            if topics != client._topics:
                continue
            client._md_update_waiter = client._loop.create_future()
            if client._md_update_fut is not None and not client._md_update_fut.done():
                client._md_update_fut.set_result(ret)
            client._md_update_fut = None

    async def _metadata_update(self, cluster_metadata: Any, topics: Any) -> Any:
        target_snapshot = self._snapshot_cluster(cluster_metadata)
        self_snapshot = (
            self._snapshot_cluster(self.cluster)
            if cluster_metadata is not self.cluster
            else None
        )
        listeners = getattr(cluster_metadata, "_listeners", None)
        saved_listeners = set(listeners) if listeners is not None else None
        if listeners is not None:
            listeners.clear()
        try:
            with outbound_dns_policy(self.allowed_hosts):
                updated = await super()._metadata_update(cluster_metadata, topics)
            # fetch_all_metadata 会传入独立的 ClusterMetadata，需与 self.cluster 一并校验。
            await self._validate_cluster_brokers(cluster_metadata)
            if cluster_metadata is not self.cluster:
                await self._validate_cluster_brokers(self.cluster)
        except BaseException:
            self._restore_cluster(cluster_metadata, target_snapshot)
            if self_snapshot is not None:
                self._restore_cluster(self.cluster, self_snapshot)
            raise
        finally:
            if listeners is not None and saved_listeners is not None:
                listeners.update(saved_listeners)
        if updated and saved_listeners:
            for listener in saved_listeners:
                listener(cluster_metadata)
        return updated


def pin_kafka_client(client: AIOKafkaClient, allowed_hosts: Iterable[str]) -> None:
    """为已构造的 aiokafka 客户端挂载出站校验子类，在 start 之前生效。"""
    entries = tuple(allowed_hosts)
    ensure_scoped_dns_guard()
    client.__class__ = PinnedKafkaClient
    client.allowed_hosts = entries
