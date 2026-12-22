"""有界 Kafka consumer 注册表；跨修订/代次共同计入来源额度。"""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from aiokafka.errors import OffsetOutOfRangeError

from agent_platform.adapters.kafka.consumer_health import KafkaConsumerHealth
from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_driver import KafkaConsumerDriver
from agent_platform.adapters.kafka.managed_ports import (
    ConsumerDriver,
    IngressReceiver,
    SubscriptionCatalog,
)
from agent_platform.adapters.kafka.managed_session import ManagedConsumerSession
from agent_platform.adapters.pools.registry import Credential, CredentialResolver
from agent_platform.adapters.pools.source_gate import SourceGate
from agent_platform.modules.kafka_triggers.contracts import (
    ConsumerRuntimeStatus,
    SubscriptionRuntime,
)
from agent_platform.shared.contracts import DomainError, ExecutionContext

logger = logging.getLogger(__name__)
ConsumerFactory = Callable[[SubscriptionRuntime, Credential], ConsumerDriver]
SourceKey = tuple[str, str]
BlockedKey = tuple[str, int, int]


class ConsumerRegistryLimits:
    """每轮只建立一个 SDK，避免一页慢来源阻塞已有订阅的拉取。"""

    STARTS_PER_CYCLE: Final = 1
    BLOCKED_CAPACITY_FACTOR: Final = 4


@dataclass
class ConsumerEntry:
    """关闭未确认的资源继续占位，不能让下一代提前取得额度。"""

    session: ManagedConsumerSession
    gate: SourceGate
    source_key: SourceKey
    opened_at: float
    stop_task: asyncio.Task[None] | None = None
    close_failed: bool = False


class ManagedConsumerRegistry:
    """每个订阅一份 consumer，时间片和游标保证超出容量时仍可轮转。"""

    def __init__(
        self,
        *,
        catalog: SubscriptionCatalog,
        ingress: IngressReceiver,
        credentials: CredentialResolver,
        options: ManagedKafkaSettings,
        trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
        factory: ConsumerFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
        health: KafkaConsumerHealth | None = None,
    ) -> None:
        self.health = health
        self.catalog = catalog
        self.ingress = ingress
        self.credentials = credentials
        self.options = options
        self.allowed_hosts = tuple(allowed_hosts)
        self.factory = factory or (
            lambda subscription, credential: KafkaConsumerDriver(
                subscription, credential, options, trusted_ca_dir, self.allowed_hosts
            )
        )
        self.clock = clock
        self.entries: dict[str, ConsumerEntry] = {}
        self.gates: dict[SourceKey, SourceGate] = {}
        self.blocked: OrderedDict[BlockedKey, str] = OrderedDict()
        self.cursor: str | None = None

    @staticmethod
    def source_key(runtime: SubscriptionRuntime) -> SourceKey:
        return runtime.tenant_id, runtime.connection.id

    @staticmethod
    def blocked_key(runtime: SubscriptionRuntime) -> BlockedKey:
        return runtime.id, runtime.revision, runtime.credential_generation

    def _remember_blocked(self, runtime: SubscriptionRuntime, code: str) -> None:
        self.blocked[self.blocked_key(runtime)] = code
        while (
            len(self.blocked)
            > self.options.max_consumers * ConsumerRegistryLimits.BLOCKED_CAPACITY_FACTOR
        ):
            self.blocked.popitem(last=False)

    def _release_finished(self, identifier: str, entry: ConsumerEntry) -> bool:
        task = entry.stop_task
        if task is None or not task.done():
            return False
        if task.cancelled() or task.exception() is not None:
            if not entry.close_failed:
                logger.error("kafka_consumer_draining_failed subscription=%s", identifier)
            entry.close_failed = True
            return False
        entry.gate.release()
        self.entries.pop(identifier, None)
        if entry.gate.active == 0:
            self.gates.pop(entry.source_key, None)
        return True

    async def drain(self, identifier: str) -> bool:
        """有界等待实际 stop；超时不取消清理任务，也不释放来源或全局容量。"""
        entry = self.entries.get(identifier)
        if entry is None:
            return True
        if entry.stop_task is None:
            entry.stop_task = asyncio.create_task(entry.session.close())
        timeout = min(
            self.options.stop_timeout_seconds,
            entry.session.subscription.connection.config.drain_timeout_seconds,
        )
        try:
            await asyncio.wait_for(asyncio.shield(entry.stop_task), timeout=timeout)
        except Exception:
            # 错误正文可能含驱动地址或认证信息，只记录资源标识和状态。
            pass
        released = self._release_finished(identifier, entry)
        if released and self.health is not None:
            await self.health.report(entry.session.subscription, None)
        return released

    async def _make_room(self, runtime: SubscriptionRuntime) -> bool:
        key = self.source_key(runtime)
        limit = min(
            runtime.connection.config.capacity("kafka"),
            runtime.connection.config.source_max_connections,
            runtime.connection.config.source_max_concurrency,
        )
        gate = self.gates.get(key)
        if gate is not None:
            gate.resize(limit)
        source_full = gate is not None and gate.active >= limit
        if len(self.entries) < self.options.max_consumers and not source_full:
            return True
        candidates = [
            (identifier, entry)
            for identifier, entry in self.entries.items()
            if entry.stop_task is None
            and self.clock() - entry.opened_at >= self.options.time_slice_seconds
            and (not source_full or entry.source_key == key)
        ]
        if not candidates:
            return False
        identifier, _ = min(candidates, key=lambda item: item[1].opened_at)
        await self.drain(identifier)
        gate = self.gates.get(key)
        return len(self.entries) < self.options.max_consumers and (
            gate is None or gate.active < limit
        )

    async def _open(self, runtime: SubscriptionRuntime) -> bool:
        now = datetime.now(UTC)
        context = ExecutionContext(
            tenant_id=runtime.tenant_id,
            actor_id=runtime.actor.id,
            run_id=runtime.id,
            deadline=now + timedelta(seconds=runtime.connection.config.connect_timeout_seconds),
            as_of_time=now,
            attempt_token=str(runtime.revision),
            workload="kafka.ingress",
            permissions=runtime.actor.permissions,
        )
        credential = await self.credentials.resolve(runtime.connection, context)
        if credential.generation != str(runtime.credential_generation):
            return False
        key = self.source_key(runtime)
        limit = min(
            runtime.connection.config.capacity("kafka"),
            runtime.connection.config.source_max_connections,
            runtime.connection.config.source_max_concurrency,
        )
        gate = self.gates.setdefault(key, SourceGate(limit))
        gate.resize(limit)
        await gate.acquire()
        try:
            driver = self.factory(runtime, credential)
        except BaseException:
            gate.release()
            if gate.active == 0:
                self.gates.pop(key, None)
            raise
        session = ManagedConsumerSession(
            runtime, driver=driver, catalog=self.catalog, ingress=self.ingress
        )
        self.entries[runtime.id] = ConsumerEntry(
            session=session, gate=gate, source_key=key, opened_at=self.clock()
        )
        try:
            await session.start()
        except BaseException:
            await self.drain(runtime.id)
            raise
        return True

    async def reconcile_once(self) -> int:
        """处理有界存量和一页候选；过滤空页仍按服务端游标继续扫描。"""
        await asyncio.gather(
            *(self._refresh(identifier, entry) for identifier, entry in tuple(self.entries.items()))
        )
        page = await self.catalog.list_enabled(
            after_id=self.cursor, limit=self.options.catalog_page_size
        )
        self.cursor = page.next_cursor
        opened = 0
        attempted = 0
        for runtime in page.items:
            if attempted >= ConsumerRegistryLimits.STARTS_PER_CYCLE:
                break
            if runtime.id in self.entries or self.blocked_key(runtime) in self.blocked:
                continue
            if not await self._make_room(runtime):
                continue
            attempted += 1
            # 只处理页的一部分时，从实际尝试项继续；直接绕回页首会让前几项反复轮转。
            self.cursor = runtime.id
            try:
                async with asyncio.timeout(self.options.start_timeout_seconds):
                    started = await self._open(runtime)
            except Exception as error:
                code = error.code if isinstance(error, DomainError) else type(error).__name__
                if code in {"KAFKA_SOURCE_CONFLICT", "KAFKA_OFFSET_UNAVAILABLE"}:
                    self._remember_blocked(runtime, code)
                if self.health is not None:
                    await self.health.report(runtime, ConsumerRuntimeStatus.ERROR)
                logger.warning(
                    "kafka_consumer_start_failed subscription=%s code=%s", runtime.id, code
                )
                continue
            opened += int(started)
        return opened

    async def _refresh(self, identifier: str, entry: ConsumerEntry) -> None:
        """检查与清理并行量受存量上限约束，多个慢关闭只消耗一次等待窗口。"""
        if entry.stop_task is not None:
            if self._release_finished(identifier, entry) and self.health is not None:
                await self.health.report(entry.session.subscription, None)
            return
        try:
            await entry.session.current()
        except Exception:
            await self.drain(identifier)

    async def _poll(self, identifier: str, entry: ConsumerEntry) -> int:
        try:
            processed = await entry.session.poll_once()
            if self.health is not None:
                await self.health.report(entry.session.subscription, ConsumerRuntimeStatus.RUNNING)
            return processed
        except Exception as error:
            code = error.code if isinstance(error, DomainError) else type(error).__name__
            if isinstance(error, OffsetOutOfRangeError):
                code = "KAFKA_OFFSET_UNAVAILABLE"
            if code in {"KAFKA_SOURCE_CONFLICT", "KAFKA_OFFSET_UNAVAILABLE"}:
                self._remember_blocked(entry.session.subscription, code)
            logger.warning("kafka_consumer_poll_failed subscription=%s code=%s", identifier, code)
            await self.drain(identifier)
            if self.health is not None:
                await self.health.report(entry.session.subscription, ConsumerRuntimeStatus.ERROR)
            return 0

    async def poll_once(self) -> int:
        """并行量严格受 max_consumers 限定，单条故障不阻止其他订阅。"""
        results = await asyncio.gather(
            *(
                self._poll(identifier, entry)
                for identifier, entry in tuple(self.entries.items())
                if entry.stop_task is None
            )
        )
        return sum(results)

    async def close(self) -> None:
        """有界并行关闭当前资源，超时后仍保留未释放记录以供检查。"""
        await asyncio.gather(*(self.drain(identifier) for identifier in tuple(self.entries)))
