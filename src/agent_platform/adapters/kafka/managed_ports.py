"""受管理消费者的窄端口；SDK 不访问平台 ORM 或自行保存凭据。"""

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from aiokafka import ConsumerRebalanceListener, TopicPartition

from agent_platform.modules.kafka_triggers.contracts import (
    IngressReceipt,
    InitializePositionsCommand,
    ReceiveKafkaCommand,
    SubscriptionRuntime,
    SubscriptionScanPage,
)
from agent_platform.modules.messages.contracts import InputRecord


class SubscriptionCatalog(Protocol):
    """服务端验证、分区起点和接入的持久化边界，由应用服务实现。"""

    async def list_enabled(
        self, *, after_id: str | None = None, limit: int = 50
    ) -> SubscriptionScanPage: ...

    async def runtime(
        self, subscription_id: str, *, expected_revision: int | None = None
    ) -> SubscriptionRuntime | None: ...

    async def initialize_positions(self, command: InitializePositionsCommand) -> dict[int, int]: ...


class IngressReceiver(Protocol):
    """接收结果只有提交完整原文及所有处理任务后才能返回 STORED。"""

    async def receive(self, command: ReceiveKafkaCommand) -> IngressReceipt: ...


@runtime_checkable
class PartitionReceiver(Protocol):
    """支持同分区有界子批原子持久化的接收端。"""

    async def receive_batch(
        self, commands: tuple[ReceiveKafkaCommand, ...]
    ) -> tuple[IngressReceipt, ...]: ...


class RouteSubmitter(Protocol):
    """从 MySQL 独立恢复各策略分支，不依赖 Kafka 再次投递。"""

    async def tick(self, *, limit: int = 50) -> int: ...


class ConsumerDriver(Protocol):
    """SDK 适配器，返回原始字节并由应用层显式确认单分区位置。"""

    async def start(self, listener: ConsumerRebalanceListener) -> None: ...

    async def stop(self) -> None: ...

    def assignment(self) -> set[TopicPartition]: ...

    async def committed(self, partition: TopicPartition) -> int | None: ...

    async def beginning_offsets(
        self, partitions: set[TopicPartition]
    ) -> dict[TopicPartition, int]: ...

    async def end_offsets(self, partitions: set[TopicPartition]) -> dict[TopicPartition, int]: ...

    def seek(self, partition: TopicPartition, offset: int) -> None: ...

    def pause(self, partitions: set[TopicPartition]) -> None: ...

    def resume(self, partitions: set[TopicPartition]) -> None: ...

    async def getmany(self) -> Mapping[TopicPartition, tuple[InputRecord, ...]]: ...

    async def commit(self, offsets: Mapping[TopicPartition, int]) -> None: ...
