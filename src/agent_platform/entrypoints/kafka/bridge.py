"""旧 Kafka 结果输出入口；输入必须通过受管理触发器进程。"""

import asyncio
from contextlib import suppress

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.outbound import KafkaResultService
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.schemas import Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


class KafkaBridge:
    """单进程稳定循环复用客户端；有界拉取/顺序接受避免无界堆积。"""

    def __init__(self, database: Database, settings: Settings, kafka: KafkaSettings) -> None:
        self.kafka = kafka
        self.results = KafkaResultService(database, settings, kafka)
        self.producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        """未配置时显式禁用；身份校验成功后才建立 broker 客户端。"""
        if not self.kafka.enabled:
            raise DomainError("KAFKA_DISABLED", "Kafka 可选通道未启用", 503)
        if self.kafka.input_topic:
            raise DomainError(
                "KAFKA_TRIGGER_MIGRATION_REQUIRED",
                "旧 INPUT_TOPIC 输入已停用；请配置数据源、Topic 和策略触发器，并启动 kafka_triggers 入口",
                409,
            )
        try:
            if self.kafka.output_topic:
                await self.results.identity.actor(Permission.READ)
                self.producer = AIOKafkaProducer(
                    enable_idempotence=True,
                    acks="all",
                    max_request_size=self.kafka.message_max_bytes,
                    **self.kafka.client_options(),
                )
                await self.producer.start()
        except BaseException:
            await self.close()
            raise

    async def publish_once(self) -> int:
        """发送确认后再写outbox；ack后进程退出可能重复相同event_id，绝不换新ID。"""
        if self.producer is None:
            raise DomainError("KAFKA_OUTPUT_DISABLED", "Kafka 结果通道未启动", 503)
        await self.results.prepare()
        sent = 0
        for _ in range(self.kafka.batch_size):
            deliveries = await self.results.claim()
            if not deliveries:
                break
            delivery = deliveries[0]
            await self.results.identity.actor(Permission.READ)
            async with asyncio.timeout(self.kafka.request_timeout_ms / 1000):
                await self.producer.send_and_wait(
                    delivery.topic,
                    key=delivery.run_id.encode(),
                    value=canonical_json(delivery.payload).encode(),
                )
            if await self.results.acknowledged(delivery):
                sent += 1
        return sent

    async def serve(self) -> None:
        """结果循环仍由旧 outbox 驱动，与受管理输入的启停分离。"""
        await self.start()
        try:
            async with asyncio.TaskGroup() as tasks:
                if self.producer:
                    tasks.create_task(self._publish_loop())
        finally:
            await self.close()

    async def _publish_loop(self) -> None:
        while True:
            try:
                await self.publish_once()
            except (KafkaError, TimeoutError):
                pass
            await asyncio.sleep(self.kafka.result_tick_seconds)

    async def close(self) -> None:
        """宿主取消后释放客户端；未确认outbox仍由下一进程补偿。"""
        if self.producer is not None:
            with suppress(Exception):
                async with asyncio.timeout(10):
                    await self.producer.stop()
            self.producer = None
