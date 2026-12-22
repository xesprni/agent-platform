"""生产 Valkey Cluster 的连接契约与 Celery Broker 适配。

名单使用 redis-py 原生集群客户端。Kombu 的 BRPOP、WATCH 和确认事务则需要
同槽、同一物理连接；沿用其队列协议，仅在新建物理连接时发现该槽的主节点。
入口为 Celery 的 broker_transport，部署参数与验证见 docs/deployment-guide.md。
"""

from collections.abc import Callable
from functools import partial
from socket import socket
from typing import Final

from kombu.transport.redis import Channel, Transport
from kombu.transport.virtual import Transport as VirtualTransport
from redis import Connection, ConnectionPool, Redis, SSLConnection
from redis.cluster import parse_cluster_slots
from redis.crc import key_slot
from redis.exceptions import AskError, ClusterDownError, ReadOnlyError, TryAgainError
from redis.exceptions import ConnectionError as BrokerConnectionError


def _slot_owner(seed_pool: ConnectionPool, slot: int) -> tuple[str, int]:
    """新队列连接通过独立有界池查询槽位；发现和业务连接使用相同认证、CA 与超时。"""
    with Redis(connection_pool=seed_pool) as seed:
        slots = parse_cluster_slots(
            seed.execute_command("CLUSTER SLOTS"), current_host=seed_pool.connection_kwargs["host"]
        )
    for (first, last), owners in slots.items():
        if first <= slot <= last:
            return owners["primary"]
    raise BrokerConnectionError("Valkey 尚无负责队列槽的主节点")


class SlotConnection(Connection):
    """建立连接时定位主节点；迁槽或主从切换时交回上层重连，不重放在途指令。"""

    def __init__(self, *, resolve_owner: Callable[[], tuple[str, int]], **kwargs: object) -> None:
        self.resolve_owner = resolve_owner
        super().__init__(**kwargs)

    def _connect(self) -> socket:
        self.host, self.port = self.resolve_owner()
        return super()._connect()

    def read_response(
        self,
        disable_decoding: bool = False,
        *,
        disconnect_on_error: bool = True,
        push_request: bool = False,
    ) -> object:
        """迁槽时丢弃当前 socket，包括尚未读完的事务回复，由新连接重新定位。"""
        try:
            return super().read_response(
                disable_decoding, disconnect_on_error=disconnect_on_error, push_request=push_request
            )
        except (AskError, TryAgainError, ClusterDownError, ReadOnlyError) as error:
            # MOVED 也是 AskError 的子类。事务或阻塞出队不能在另一条连接上续跑。
            self.disconnect()
            raise BrokerConnectionError("Valkey 队列槽暂不可用，需要重新发现") from error


class SlotTLSConnection(SlotConnection, SSLConnection):
    """在发现的主节点上建立 TLS，使用该节点的主机名校验证书。"""


class BrokerChannel(Channel):
    """保留 Kombu 的阻塞消费、确认、重投与 Pub/Sub，两个连接池使用相同槽。"""

    connection_class = SlotConnection
    connection_class_ssl = SlotTLSConnection

    def _connparams(self, asynchronous: bool = False) -> dict:
        parameters = super()._connparams(asynchronous)
        seed_parameters = dict(parameters)
        seed_parameters["connection_class"] = (
            SSLConnection if self.connection.client.ssl else Connection
        )
        seed_pool = ConnectionPool(**seed_parameters)
        self._discovery_pools.append(seed_pool)
        parameters["resolve_owner"] = partial(
            _slot_owner, seed_pool, key_slot(self.global_keyprefix.encode())
        )
        return parameters

    def __init__(self, connection: VirtualTransport, **kwargs: object) -> None:
        # Kombu 分别构建同步和异步池；发现池随通道退出或 fork 后一起释放。
        self._discovery_pools: list[ConnectionPool] = []
        super().__init__(connection, **kwargs)

    def _disconnect_pools(self) -> None:
        try:
            super()._disconnect_pools()
        finally:
            for pool in self._discovery_pools:
                pool.disconnect()
            self._discovery_pools.clear()

    def _has_queue(self, queue: str, **kwargs: object) -> bool:
        # 锁版 Kombu 的 EXISTS 不加全局前缀，LLEN 则按真实优先级队列加前缀。
        return self._size(queue) > 0


class ValkeyBrokerTransport(Transport):
    """Celery 的可选分片传输，仅在部署显式启用时装配。"""

    Channel = BrokerChannel
    PATH: Final = "agent_platform.adapters.valkey_cluster:ValkeyBrokerTransport"
