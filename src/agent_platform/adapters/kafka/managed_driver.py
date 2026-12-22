"""aiokafka 长寿命消费者适配；起点和确认完全由受管理接入决定。"""

import asyncio
import ssl
from collections.abc import Mapping

from aiokafka import AIOKafkaConsumer, ConsumerRebalanceListener, TopicPartition

from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.pinned_client import pin_kafka_client
from agent_platform.adapters.pools.registry import Credential
from agent_platform.modules.kafka_triggers.contracts import SubscriptionRuntime
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import (
    ensure_scoped_dns_guard,
    format_host_port,
    parse_host_port,
    resolve_trusted_ca_file,
    validate_resolved_host,
)


class KafkaConsumerDriver:
    """每个 Topic 订阅一个客户端；不能按策略建立消费者或自动重置位置。"""

    def __init__(
        self,
        subscription: SubscriptionRuntime,
        credential: Credential,
        options: ManagedKafkaSettings,
        trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
    ) -> None:
        config = subscription.connection.config
        if config.kafka_security_protocol.startswith("SASL") and not credential.username:
            raise DomainError("KAFKA_CREDENTIAL_REQUIRED", "Kafka SASL 连接需要服务端凭据")
        self.subscription = subscription
        self.options = options
        self.allowed_hosts = tuple(allowed_hosts)
        self._config = config
        self._credential = credential
        self._trusted_ca_dir = trusted_ca_dir
        self.consumer: AIOKafkaConsumer | None = None

    @staticmethod
    def _parse_address(address: str) -> tuple[str, int]:
        return parse_host_port(address, default_port=9092)

    @staticmethod
    def _render_address(host: str, port: int) -> str:
        return format_host_port(host, port)

    def _build_consumer(self, bootstrap_servers: tuple[str, ...]) -> AIOKafkaConsumer:
        config = self._config
        credential = self._credential
        consumer = AIOKafkaConsumer(
            bootstrap_servers=bootstrap_servers,
            group_id=self.subscription.consumer_group,
            enable_auto_commit=False,
            auto_offset_reset="none",
            max_poll_records=self.options.batch_size,
            fetch_max_bytes=self.options.max_fetch_bytes,
            max_partition_fetch_bytes=self.options.max_fetch_bytes,
            request_timeout_ms=int(config.read_timeout_seconds * 1000),
            security_protocol=config.kafka_security_protocol,
            ssl_context=ssl.create_default_context(
                cafile=resolve_trusted_ca_file(config.ca_file, self._trusted_ca_dir)
            )
            if "SSL" in config.kafka_security_protocol
            else None,
            sasl_mechanism=config.kafka_sasl_mechanism,
            sasl_plain_username=credential.username,
            sasl_plain_password=credential.password,
        )
        pin_kafka_client(consumer._client, self.allowed_hosts)
        return consumer

    def _require_consumer(self) -> AIOKafkaConsumer:
        if self.consumer is None:
            raise DomainError("KAFKA_NOT_STARTED", "Kafka 消费者尚未启动", 503)
        return self.consumer

    async def start(self, listener: ConsumerRebalanceListener) -> None:
        """仅启动显式 Topic；失败时由注册表统一追踪清理和额度。"""
        # Validate every bootstrap address inside the startup deadline. This
        # covers managed ingress, whose long-lived consumer otherwise bypasses
        # the regular connection-pool SSRF boundary.
        async with asyncio.timeout(self.subscription.connection.config.connect_timeout_seconds):
            ensure_scoped_dns_guard()
            resolved_bootstrap: list[str] = []
            for address in self._config.kafka_bootstrap_servers:
                host, port = self._parse_address(address)
                await validate_resolved_host(host, port, allowlist=self.allowed_hosts)
                resolved_bootstrap.append(self._render_address(host, port))
        self.consumer = self._build_consumer(tuple(resolved_bootstrap))
        self.consumer.subscribe(topics=[self.subscription.topic], listener=listener)
        async with asyncio.timeout(self.subscription.connection.config.connect_timeout_seconds):
            await self.consumer.start()

    async def stop(self) -> None:
        """不自行吞掉关闭异常；注册表保留未完成资源的占用。"""
        if self.consumer is not None:
            await self.consumer.stop()

    def assignment(self) -> set[TopicPartition]:
        return self._require_consumer().assignment()

    async def committed(self, partition: TopicPartition) -> int | None:
        return await self._require_consumer().committed(partition)

    async def beginning_offsets(self, partitions: set[TopicPartition]) -> dict[TopicPartition, int]:
        return await self._require_consumer().beginning_offsets(partitions)

    async def end_offsets(self, partitions: set[TopicPartition]) -> dict[TopicPartition, int]:
        return await self._require_consumer().end_offsets(partitions)

    def seek(self, partition: TopicPartition, offset: int) -> None:
        self._require_consumer().seek(partition, offset)

    def pause(self, partitions: set[TopicPartition]) -> None:
        self._require_consumer().pause(*partitions)

    def resume(self, partitions: set[TopicPartition]) -> None:
        self._require_consumer().resume(*partitions)

    async def getmany(self) -> Mapping[TopicPartition, tuple[InputRecord, ...]]:
        records = await self._require_consumer().getmany(
            timeout_ms=self.options.poll_timeout_ms, max_records=self.options.batch_size
        )
        return {
            partition: tuple(
                InputRecord(
                    topic=record.topic,
                    partition=record.partition,
                    offset=record.offset,
                    value=record.value,
                    key=record.key,
                    headers=tuple(record.headers),
                    timestamp=record.timestamp,
                )
                for record in batch
            )
            for partition, batch in records.items()
        }

    async def commit(self, offsets: Mapping[TopicPartition, int]) -> None:
        await self._require_consumer().commit(dict(offsets))
