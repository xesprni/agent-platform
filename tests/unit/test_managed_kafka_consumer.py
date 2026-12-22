"""消费者边界回归：不提前确认、固定起点、配置隔离和关闭额度均可观察。"""

import asyncio
from collections import deque
from dataclasses import replace
from types import MappingProxyType

import pytest
from aiokafka import ConsumerRebalanceListener, TopicPartition

from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_driver import KafkaConsumerDriver
from agent_platform.adapters.kafka.managed_registry import ManagedConsumerRegistry
from agent_platform.adapters.kafka.managed_session import ManagedConsumerSession
from agent_platform.adapters.pools.registry import Credential
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.entrypoints.kafka.bridge import KafkaBridge
from agent_platform.entrypoints.kafka_triggers.runner import ManagedKafkaRunner
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.kafka_triggers.contracts import (
    IngressReceipt,
    IngressStatus,
    InitializePositionsCommand,
    InitialPosition,
    ReceiveKafkaCommand,
    SubscriptionRuntime,
    SubscriptionScanPage,
)
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext


def subscription(identifier="subscription-a", *, initial=InitialPosition.EARLIEST):
    return SubscriptionRuntime(
        id=identifier,
        tenant_id="tenant-a",
        revision=1,
        topic="events",
        source_id=identifier,
        consumer_group="group-" + identifier,
        initial_position=initial,
        connection=ConnectionSnapshot(
            id="connection-a",
            revision=1,
            kind="kafka",
            config=ConnectionConfig(
                kafka_bootstrap_servers=["localhost:9092"],
                pool_size=1,
                source_max_connections=1,
                source_max_concurrency=1,
            ),
        ),
        credential_generation=1,
        actor=Actor(
            internal_id=1,
            id="service-a",
            tenant_id="tenant-a",
            username="ingress",
            kind="service",
            permissions=frozenset({"read", "execute", "data.read"}),
        ),
        partition_offsets=MappingProxyType({}),
    )


class Catalog:
    """持久应用服务替身，只验证 SDK 与持久边界，不声称证明 MySQL 锁。"""

    def __init__(self, runtimes):
        self.runtimes = {runtime.id: runtime for runtime in runtimes}
        self.positions: dict[str, dict[int, int]] = {}
        self.commands: list[InitializePositionsCommand] = []
        self.pages: dict[str | None, SubscriptionScanPage] | None = None
        self.cursors: list[str | None] = []

    async def list_enabled(self, *, after_id=None, limit=50):
        self.cursors.append(after_id)
        if self.pages is not None:
            return self.pages[after_id]
        rows = tuple(
            runtime
            for identifier, runtime in sorted(self.runtimes.items())
            if after_id is None or identifier > after_id
        )[:limit]
        return SubscriptionScanPage(
            items=rows, next_cursor=rows[-1].id if len(rows) == limit else None
        )

    async def runtime(self, subscription_id, *, expected_revision=None):
        return self.runtimes.get(subscription_id)

    async def initialize_positions(self, command):
        self.commands.append(command)
        saved = self.positions.setdefault(command.subscription_id, {})
        for partition, offset in command.positions.items():
            saved.setdefault(partition, offset)
        return dict(saved)


class Receiver:
    def __init__(self):
        self.commands: list[ReceiveKafkaCommand] = []
        self.status = IngressStatus.STORED
        self.error: Exception | None = None
        self.after_receive = None

    async def receive(self, command):
        self.commands.append(command)
        if self.error:
            raise self.error
        if self.after_receive:
            self.after_receive()
        return IngressReceipt(status=self.status, message_id="message-a", route_count=2)


class Driver:
    def __init__(self):
        self.partitions = {TopicPartition("events", 0), TopicPartition("events", 1)}
        self.low = {partition: 0 for partition in self.partitions}
        self.high = {partition: 100 for partition in self.partitions}
        self.committed_values: dict[TopicPartition, int | None] = {}
        self.seeks: list[tuple[TopicPartition, int]] = []
        self.commits: list[dict[TopicPartition, int]] = []
        self.batches = deque()
        self.stop_event: asyncio.Event | None = None
        self.stopped = False
        self.commit_error: BaseException | None = None
        self.paused: set[TopicPartition] = set()

    async def start(self, listener: ConsumerRebalanceListener):
        await listener.on_partitions_assigned(self.partitions)

    async def stop(self):
        if self.stop_event is not None:
            await self.stop_event.wait()
        self.stopped = True

    def assignment(self):
        return self.partitions

    async def committed(self, partition):
        return self.committed_values.get(partition)

    async def beginning_offsets(self, partitions):
        return {partition: self.low[partition] for partition in partitions}

    async def end_offsets(self, partitions):
        return {partition: self.high[partition] for partition in partitions}

    def seek(self, partition, offset):
        self.seeks.append((partition, offset))

    def pause(self, partitions):
        self.paused.update(partitions)

    def resume(self, partitions):
        self.paused.difference_update(partitions)

    async def getmany(self):
        return self.batches.popleft() if self.batches else {}

    async def commit(self, offsets):
        if self.commit_error is not None:
            raise self.commit_error
        self.commits.append(dict(offsets))
        self.committed_values.update(offsets)


class Credentials:
    async def resolve(self, connection: ConnectionSnapshot, context: ExecutionContext):
        assert connection.id == "connection-a"
        assert context.tenant_id == "tenant-a"
        return Credential(generation="1")


async def test_kafka_consumer_validates_before_constructing_with_pinned_bootstrap(monkeypatch):
    captured: dict[str, object] = {}

    class FakeConsumer:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self._client = object()

        def subscribe(self, **kwargs):
            captured["subscription"] = kwargs

        async def start(self):
            captured["started"] = True

        async def stop(self):
            captured["stopped"] = True

    async def resolve(host, port, *, allowlist):
        assert host == "localhost" and port == 9092 and allowlist == ()
        return ("203.0.113.12",)

    monkeypatch.setattr(
        "agent_platform.adapters.kafka.managed_driver.AIOKafkaConsumer", FakeConsumer
    )
    monkeypatch.setattr(
        "agent_platform.adapters.kafka.managed_driver.validate_resolved_host", resolve
    )
    monkeypatch.setattr(
        "agent_platform.adapters.kafka.managed_driver.pin_kafka_client",
        lambda client, allowed_hosts: captured.update(pinned_hosts=allowed_hosts),
    )
    driver = KafkaConsumerDriver(
        subscription(),
        Credential(generation="1"),
        ManagedKafkaSettings(_env_file=None),
    )
    assert driver.consumer is None
    await driver.start(object())
    assert captured["bootstrap_servers"] == ("localhost:9092",)
    assert captured["pinned_hosts"] == ()
    assert captured["started"] is True


async def session_fixture(*, initial=InitialPosition.EARLIEST):
    runtime = subscription(initial=initial)
    catalog, receiver, driver = Catalog([runtime]), Receiver(), Driver()
    session = ManagedConsumerSession(runtime, driver=driver, catalog=catalog, ingress=receiver)
    await session.start()
    driver.seeks.clear()
    return session, catalog, receiver, driver


async def test_stored_receipt_confirms_only_each_processed_partition_and_full_metadata():
    session, _, receiver, driver = await session_fixture()
    first, second = sorted(driver.partitions)
    record = InputRecord(
        topic="events",
        partition=0,
        offset=7,
        value=b"raw",
        key=b"key",
        headers=(("trace", b"a"), ("trace", b"b")),
        timestamp=123,
    )
    driver.batches.append({first: (record,), second: ()})
    assert await session.poll_once() == 1
    assert driver.commits == [{first: 8}]
    assert receiver.commands[0].record == record
    assert receiver.commands[0].expected_credential_generation == 1


@pytest.mark.parametrize("failure", ["database", "no_route"])
async def test_unstored_or_unmatched_message_never_confirms_and_rewinds_all_prefetch(failure):
    session, _, receiver, driver = await session_fixture()
    first, second = sorted(driver.partitions)
    driver.batches.append(
        {
            first: (InputRecord(topic="events", partition=0, offset=7, value=b"one"),),
            second: (InputRecord(topic="events", partition=1, offset=12, value=b"two"),),
        }
    )
    if failure == "database":
        receiver.error = OSError("unavailable")
    else:
        receiver.status = IngressStatus.NO_ROUTE
    with pytest.raises((OSError, DomainError)):
        await session.poll_once()
    assert driver.commits == []
    assert driver.seeks == [(first, 7), (second, 12)]


async def test_commit_failure_keeps_stored_message_and_rewinds_for_idempotent_redelivery():
    session, _, receiver, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    driver.batches.append(
        {partition: (InputRecord(topic="events", partition=0, offset=4, value=b"x"),)}
    )
    driver.commit_error = OSError("ack unavailable")
    with pytest.raises(OSError):
        await session.poll_once()
    assert len(receiver.commands) == 1
    assert driver.commits == []
    assert driver.seeks == [(partition, 4)]


async def test_cancellation_after_store_does_not_skip_unconfirmed_source():
    session, _, receiver, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    driver.batches.append(
        {partition: (InputRecord(topic="events", partition=0, offset=2, value=b"x"),)}
    )
    driver.commit_error = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await session.poll_once()
    assert len(receiver.commands) == 1
    assert driver.commits == []
    assert driver.seeks == [(partition, 2)]


async def test_credential_rotation_between_records_prevents_new_old_generation_receipt():
    session, catalog, receiver, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    driver.batches.append(
        {
            partition: tuple(
                InputRecord(topic="events", partition=0, offset=offset, value=b"x")
                for offset in (2, 3)
            )
        }
    )
    receiver.after_receive = lambda: catalog.runtimes.update(
        {session.subscription.id: replace(session.subscription, credential_generation=2)}
    )
    with pytest.raises(DomainError, match="订阅已停用或配置变化"):
        await session.poll_once()
    assert len(receiver.commands) == 1
    assert driver.commits == [{partition: 3}]


async def test_latest_initialization_is_persisted_once_and_restart_uses_original_boundary():
    session, catalog, receiver, driver = await session_fixture(initial=InitialPosition.LATEST)
    assert set(catalog.positions[session.subscription.id].values()) == {100}
    replacement = Driver()
    replacement.high = {partition: 200 for partition in replacement.partitions}
    restarted = ManagedConsumerSession(
        session.subscription, driver=replacement, catalog=catalog, ingress=receiver
    )
    await restarted.start()
    assert {offset for _, offset in replacement.seeks} == {100}
    assert all(command.expected_credential_generation == 1 for command in catalog.commands)


async def test_committed_offset_takes_precedence_over_first_start_boundary():
    runtime = subscription(initial=InitialPosition.LATEST)
    catalog, driver = Catalog([runtime]), Driver()
    catalog.positions[runtime.id] = {0: 10, 1: 10}
    driver.committed_values = {partition: 70 for partition in driver.partitions}
    session = ManagedConsumerSession(runtime, driver=driver, catalog=catalog, ingress=Receiver())
    await session.start()
    assert {offset for _, offset in driver.seeks} == {70}


async def test_expired_offset_is_explicit_error_and_does_not_seek_to_latest():
    runtime = subscription(initial=InitialPosition.LATEST)
    catalog, driver = Catalog([runtime]), Driver()
    catalog.positions[runtime.id] = {0: 10, 1: 10}
    driver.low = {partition: 20 for partition in driver.partitions}
    session = ManagedConsumerSession(runtime, driver=driver, catalog=catalog, ingress=Receiver())
    with pytest.raises(DomainError) as error:
        await session.start()
    assert error.value.code == "KAFKA_OFFSET_UNAVAILABLE"
    assert driver.seeks == []
    assert driver.paused == driver.partitions


async def test_rebalance_revocation_never_confirms_partition_no_longer_owned():
    session, _, receiver, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    driver.batches.append(
        {partition: (InputRecord(topic="events", partition=0, offset=2, value=b"x"),)}
    )
    receiver.after_receive = lambda: driver.partitions.remove(partition)
    with pytest.raises(DomainError) as error:
        await session.poll_once()
    assert error.value.code == "KAFKA_ASSIGNMENT_CHANGED"
    assert driver.commits == []
    assert driver.seeks == []


async def test_empty_filtered_catalog_page_preserves_next_cursor():
    runtime = subscription()
    catalog = Catalog([runtime])
    catalog.pages = {
        None: SubscriptionScanPage(items=(), next_cursor="filtered-page-end"),
        "filtered-page-end": SubscriptionScanPage(items=(runtime,), next_cursor=None),
    }
    driver = Driver()
    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None),
        factory=lambda *_: driver,
    )
    assert await registry.reconcile_once() == 0
    assert await registry.reconcile_once() == 1
    assert catalog.cursors == [None, "filtered-page-end"]
    await registry.close()


async def test_capacity_rotates_subscriptions_only_after_time_slice():
    runtimes = [subscription("first"), subscription("second")]
    catalog = Catalog(runtimes)
    clock = [0.0]
    created: list[Driver] = []

    def factory(*_):
        driver = Driver()
        created.append(driver)
        return driver

    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None, max_consumers=1, time_slice_seconds=1),
        factory=factory,
        clock=lambda: clock[0],
    )
    await registry.reconcile_once()
    assert set(registry.entries) == {"first"}
    await registry.reconcile_once()
    assert len(created) == 1
    clock[0] = 2
    await registry.reconcile_once()
    assert set(registry.entries) == {"second"}
    assert created[0].stopped
    assert len(registry.entries) == 1
    await registry.close()


async def test_draining_timeout_keeps_capacity_until_driver_really_closed():
    first, second = subscription("first"), subscription("second")
    catalog = Catalog([first])
    original = Driver()
    original.stop_event = asyncio.Event()
    created: list[Driver] = []

    def factory(*_):
        driver = original if not created else Driver()
        created.append(driver)
        return driver

    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None, max_consumers=1, stop_timeout_seconds=0.01),
        factory=factory,
    )
    await registry.reconcile_once()
    assert not await registry.drain(first.id)
    catalog.runtimes = {second.id: second}
    await registry.reconcile_once()
    assert len(created) == 1
    assert registry.gates[(first.tenant_id, first.connection.id)].active == 1
    original.stop_event.set()
    await asyncio.sleep(0)
    await registry.reconcile_once()
    assert set(registry.entries) == {second.id}
    assert len(created) == 2
    await registry.close()


async def test_old_environment_input_is_rejected_before_any_broker_client_starts():
    from cryptography.fernet import Fernet
    from pydantic import SecretStr

    from agent_platform.adapters.kafka.config import KafkaSettings

    settings = Settings(
        _env_file=None,
        secret_key=SecretStr("test-secret-key-for-consumer-unit-test"),
        credential_key=SecretStr(Fernet.generate_key().decode()),
    )
    database = Database(settings)
    config = KafkaSettings(
        _env_file=None,
        enabled=True,
        bootstrap_servers=["localhost:9092"],
        service_token=SecretStr("not-used"),
        input_topic="old-topic",
        allowed_scenarios=["old"],
    )
    bridge = KafkaBridge(database, settings, config)
    try:
        with pytest.raises(DomainError) as error:
            await bridge.start()
        assert error.value.code == "KAFKA_TRIGGER_MIGRATION_REQUIRED"
        assert bridge.producer is None
    finally:
        await database.close()


async def test_start_waits_for_async_assignment_before_exposing_consumer():
    """真实 SDK 可先返回 start，再异步分配；调用方不能过早读取 NoOffset。"""
    runtime, driver, receiver = subscription(), Driver(), Receiver()
    catalog = Catalog([runtime])
    listener_ready = asyncio.Event()

    class DelayedDriver(Driver):
        async def start(self, listener):
            self.listener = listener
            listener_ready.set()

    driver = DelayedDriver()
    session = ManagedConsumerSession(runtime, driver=driver, catalog=catalog, ingress=receiver)
    starting = asyncio.create_task(session.start())
    await listener_ready.wait()
    assert not starting.done()
    assert catalog.positions == {}
    await driver.listener.on_partitions_assigned(driver.partitions)
    await starting
    assert session.ready_partitions == driver.partitions
    assert catalog.positions[runtime.id] == {0: 0, 1: 0}


async def test_runner_recovers_routes_without_any_enabled_subscription():
    """已接收任务的恢复不能依赖仍有活动消费者；两个循环共同部署。"""
    catalog = Catalog([])
    options = ManagedKafkaSettings(_env_file=None, tick_seconds=0.05)
    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=options,
        factory=lambda *_: Driver(),
    )
    called = asyncio.Event()

    class Routes:
        async def tick(self, *, limit=50):
            assert limit == options.submit_batch_size
            called.set()
            return 1

    runner = ManagedKafkaRunner(registry=registry, routes=Routes(), options=options)
    running = asyncio.create_task(runner.serve())
    await called.wait()
    assert catalog.cursors == [None]
    assert registry.entries == {}
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running


async def test_failed_client_start_is_closed_before_its_capacity_is_reused():
    runtime, driver = subscription(), Driver()
    catalog = Catalog([runtime])

    class FailingDriver(Driver):
        async def start(self, listener):
            raise OSError("unavailable")

    driver = FailingDriver()
    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None),
        factory=lambda *_: driver,
    )
    assert await registry.reconcile_once() == 0
    assert driver.stopped
    assert registry.entries == {}
    assert registry.gates == {}


async def test_generation_changed_during_secret_resolution_creates_no_client():
    runtime, catalog = subscription(), Catalog([subscription()])

    class NewCredentials:
        async def resolve(self, connection, context):
            return Credential(generation="2")

    def factory(*_):
        pytest.fail("旧代次不应建立 SDK 客户端")

    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=NewCredentials(),
        options=ManagedKafkaSettings(_env_file=None),
        factory=factory,
    )
    assert await registry.reconcile_once() == 0
    assert registry.entries == {} and registry.gates == {}
    assert runtime.credential_generation == 1


async def test_one_start_per_cycle_keeps_a_page_of_slow_sources_bounded():
    base = subscription()
    connection = ConnectionSnapshot(
        id="connection-a",
        revision=1,
        kind="kafka",
        config=ConnectionConfig(
            kafka_bootstrap_servers=["localhost:9092"],
            pool_size=2,
            source_max_connections=2,
            source_max_concurrency=2,
        ),
    )
    first = replace(base, id="first", connection=connection)
    second = replace(base, id="second", consumer_group="group-second", connection=connection)
    catalog = Catalog([first, second])
    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None),
        factory=lambda *_: Driver(),
    )
    assert await registry.reconcile_once() == 1
    assert set(registry.entries) == {"first"}
    assert await registry.reconcile_once() == 1
    assert set(registry.entries) == {"first", "second"}
    await registry.close()


async def test_more_subscriptions_than_capacity_do_not_starve_later_ids():
    runtimes = [subscription(identifier) for identifier in ("a", "b", "c", "d")]
    catalog = Catalog(runtimes)
    clock = [0.0]
    visited: list[str] = []

    def factory(runtime, credential):
        visited.append(runtime.id)
        return Driver()

    registry = ManagedConsumerRegistry(
        catalog=catalog,
        ingress=Receiver(),
        credentials=Credentials(),
        options=ManagedKafkaSettings(_env_file=None, max_consumers=1, time_slice_seconds=1),
        factory=factory,
        clock=lambda: clock[0],
    )
    for _ in runtimes:
        await registry.reconcile_once()
        clock[0] += 2
    assert visited == ["a", "b", "c", "d"]
    assert catalog.cursors == [None, "a", "b", "c"]
    await registry.close()


async def test_filtered_message_is_acknowledged_after_durable_skip():
    """已持久化的未命中消息可以前进，不因规则过滤卡住分区。"""
    session, _, receiver, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    receiver.status = IngressStatus.FILTERED
    driver.batches.append(
        {partition: (InputRecord(topic="events", partition=0, offset=5, value=b"{}"),)}
    )
    assert await session.poll_once() == 1
    assert driver.commits == [{partition: 6}]
