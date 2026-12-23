"""单订阅的分区初始化、接收和确认；配置变更不能越过持久接收边界。"""

import asyncio
from collections.abc import Mapping

from aiokafka import ConsumerRebalanceListener, TopicPartition

from agent_platform.adapters.kafka.managed_ports import (
    ConsumerDriver,
    IngressReceiver,
    PartitionReceiver,
    SubscriptionCatalog,
)
from agent_platform.modules.kafka_triggers.contracts import (
    IngressStatus,
    InitializePositionsCommand,
    InitialPosition,
    KafkaTriggerLimits,
    ReceiveKafkaCommand,
    SubscriptionRuntime,
)
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.shared.contracts import DomainError


class ManagedConsumerSession(ConsumerRebalanceListener):
    """每次接收均重验配置，只有原文和完整分支集合已提交才确认 offset。"""

    def __init__(
        self,
        subscription: SubscriptionRuntime,
        *,
        driver: ConsumerDriver,
        catalog: SubscriptionCatalog,
        ingress: IngressReceiver,
    ) -> None:
        self.subscription = subscription
        self.driver = driver
        self.catalog = catalog
        self.ingress = ingress
        self.ready_partitions: set[TopicPartition] = set()
        self.assignment_epoch = 0
        self.assignment_error: Exception | None = None
        self.assignment_ready = asyncio.Event()

    async def start(self) -> None:
        await self.driver.start(self)
        await self.wait_assignment()

    async def wait_assignment(self) -> None:
        """等待回调完成后才读取；SDK 会在异步回调期间提前暴露 NoOffset 错误。"""
        timeout = max(
            self.subscription.connection.config.connect_timeout_seconds,
            self.subscription.connection.config.read_timeout_seconds,
        )
        async with asyncio.timeout(timeout):
            await self.assignment_ready.wait()
        if self.assignment_error is not None:
            raise self.assignment_error

    async def close(self) -> None:
        await self.driver.stop()

    async def current(self) -> SubscriptionRuntime:
        """秘密代次和公开修订均参与检查，不能沿用旧 SDK 接收新事实。"""
        runtime = await self.catalog.runtime(self.subscription.id)
        if (
            runtime is None
            or runtime.revision != self.subscription.revision
            or runtime.credential_generation != self.subscription.credential_generation
            or runtime.connection != self.subscription.connection
        ):
            raise DomainError("KAFKA_SUBSCRIPTION_CHANGED", "Kafka 订阅已停用或配置变化", 409)
        return runtime

    async def on_partitions_revoked(self, revoked: set[TopicPartition]) -> None:
        """已提交的分区位置由 broker 保留，未确认记录交由新持有者幂等接收。"""
        self.assignment_epoch += 1
        self.ready_partitions.difference_update(revoked)
        self.assignment_ready.clear()

    async def on_partitions_assigned(self, assigned: set[TopicPartition]) -> None:
        """先持久首次位置再 seek；重启不重新计算 latest，过期位置不自动跳过。"""
        if not assigned:
            self.assignment_ready.set()
            return
        self.assignment_error = None
        self.driver.pause(assigned)
        try:
            await self.initialize_assignment(assigned)
        except Exception as error:
            # SDK 回调异常可能只写后台日志；持有错误交给宿主处理，避免无起点时默默消费。
            self.assignment_error = error
            self.assignment_ready.set()
            return
        self.driver.resume(assigned)
        self.assignment_ready.set()

    async def initialize_assignment(self, assigned: set[TopicPartition]) -> None:
        """在暂停的新 assignment 上建立边界，所有值仍由持久服务裁决。"""
        runtime = await self.current()
        beginnings = await self.driver.beginning_offsets(assigned)
        endings = await self.driver.end_offsets(assigned)
        committed = {partition: await self.driver.committed(partition) for partition in assigned}
        proposals: dict[int, int] = {}
        for partition in assigned:
            value = committed[partition]
            if value is None:
                value = (
                    endings[partition]
                    if runtime.initial_position == InitialPosition.LATEST
                    else beginnings[partition]
                )
            proposals[partition.partition] = value
        # 返回首次并发初始化的胜出值；当前 snapshot 可能尚未包含另一进程刚保存的起点。
        positions = await self.catalog.initialize_positions(
            InitializePositionsCommand(
                subscription_id=runtime.id,
                expected_revision=runtime.revision,
                positions=proposals,
                expected_credential_generation=runtime.credential_generation,
            )
        )
        for partition in assigned:
            offset = committed[partition]
            if offset is None:
                offset = positions[partition.partition]
            if not beginnings[partition] <= offset <= endings[partition]:
                raise DomainError(
                    "KAFKA_OFFSET_UNAVAILABLE", "已保存的 Kafka 消费位置不在当前保留范围内", 409
                )
            self.driver.seek(partition, offset)
        self.ready_partitions.update(assigned)

    def rewind(self, batches: Mapping[TopicPartition, tuple[InputRecord, ...]]) -> None:
        """恢复本轮预取起点；已持久项可以重读，未接受分区不能被跳过。"""
        assigned = self.driver.assignment()
        for partition, records in batches.items():
            if records and partition in assigned:
                self.driver.seek(partition, records[0].offset)

    async def poll_once(self) -> int:
        """返回已持久并确认条数；异常/NO_ROUTE 不确认，宿主负责关闭或重试。"""
        await self.current()
        await self.wait_assignment()
        batches = await self.driver.getmany()
        epoch = self.assignment_epoch
        if self.assignment_error is not None:
            raise self.assignment_error
        processed = 0
        try:
            for partition, records in batches.items():
                # 原单条接收端没有批内共享锁，仍逐条校验并提交，避免凭据轮换后越权。
                batched = isinstance(self.ingress, PartitionReceiver)
                size = KafkaTriggerLimits.PARTITION_BATCH if batched else 1
                for start in range(0, len(records), size):
                    self._require_partition(partition, epoch)
                    chunk = records[start : start + size]
                    if any(
                        record.partition != partition.partition
                        or record.topic != partition.topic
                        or (
                            start + index > 0 and record.offset <= records[start + index - 1].offset
                        )
                        for index, record in enumerate(chunk)
                    ):
                        raise DomainError("KAFKA_SOURCE_CONFLICT", "分区坐标不一致或顺序异常", 409)
                    runtime = self.subscription if batched else await self.current()
                    commands = tuple(
                        ReceiveKafkaCommand(
                            subscription_id=runtime.id,
                            expected_revision=runtime.revision,
                            record=record,
                            expected_credential_generation=runtime.credential_generation,
                        )
                        for record in chunk
                    )
                    if isinstance(self.ingress, PartitionReceiver):
                        receipts = await self.ingress.receive_batch(commands)
                    else:
                        receipts = (await self.ingress.receive(commands[0]),)
                    if len(receipts) != len(chunk) or any(
                        receipt.status not in {IngressStatus.STORED, IngressStatus.FILTERED}
                        for receipt in receipts
                    ):
                        raise DomainError(
                            "KAFKA_SUBSCRIPTION_CHANGED", "消息已不匹配启用的 Kafka 触发器", 409
                        )
                    self._require_partition(partition, epoch)
                    # 只提交连续成功的已拉取前缀，压缩主题本身允许数字位点有空隙。
                    if not batched or start + size >= len(records):
                        await self.driver.commit({partition: chunk[-1].offset + 1})
                    processed += len(chunk)
        except BaseException:
            if epoch == self.assignment_epoch:
                self.rewind(batches)
            raise
        return processed

    def _require_partition(self, partition: TopicPartition, epoch: int) -> None:
        """即使同名分区重新分配，旧批次也不能提交新一代位点。"""
        if (
            epoch != self.assignment_epoch
            or partition not in self.ready_partitions
            or partition not in self.driver.assignment()
        ):
            raise DomainError("KAFKA_ASSIGNMENT_CHANGED", "Kafka 分区已转移", 409)
