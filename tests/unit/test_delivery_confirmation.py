"""真实 Worker 与 Kafka sink 的回执边界，目标确认和平台事务错误通过替身注入。"""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiokafka import AIOKafkaProducer
from sqlalchemy.exc import OperationalError

from agent_platform.adapters.delivery.sinks import KafkaResultSink, ResultSinkRegistry, SinkRequest
from agent_platform.adapters.pools.registry import PoolRegistry, PoolResource
from agent_platform.modules.deliveries.service import (
    DeliveryClaim,
    DeliveryOutcome,
    DeliveryService,
)
from agent_platform.modules.deliveries.worker import DeliveryWorker, DeliveryWorkerSettings
from agent_platform.modules.policies.output_contracts import ResultOutput


@pytest.fixture
def kafka_delivery():
    """使用真实发送适配器，固定 Kafka 返回坐标，借用与数据库提交可独立注入故障。"""
    claim = Mock(spec=DeliveryClaim)
    claim.connection = Mock()
    claim.context = Mock()
    claim.request = SinkRequest(
        delivery_id="delivery",
        tenant_id="tenant",
        event_id="event",
        payload={"run_id": "run"},
        payload_digest="fixed",
        output=ResultOutput(id="kafka", kind="kafka", connection_ref="broker", topic="result"),
        redis_command=None,
        expires_at=None,
    )
    producer = Mock(spec=AIOKafkaProducer)
    producer.send_and_wait.return_value = SimpleNamespace(topic="result", partition=2, offset=12)
    service = Mock(spec=DeliveryService)
    service.claim.return_value = claim
    pools = Mock(spec=PoolRegistry)
    pools.lease.return_value = nullcontext(PoolResource(producer=producer))
    sinks = Mock(spec=ResultSinkRegistry)
    sinks.get.return_value = KafkaResultSink()
    worker = DeliveryWorker(
        service,
        pools,
        sinks,
        settings=DeliveryWorkerSettings(confirmation_attempts=3, confirmation_backoff_seconds=0),
    )
    return worker, service, producer


def database_error(code: int) -> OperationalError:
    return OperationalError(None, None, Exception(code))


@pytest.mark.parametrize(
    "error_code,finish_result",
    [(1213, True), (2013, False)],
    ids=["deadlock-before-commit", "ack-lost-after-commit-or-stale-token"],
)
async def test_kafka_confirmation_retries_only_fenced_receipt(
    kafka_delivery, error_code, finish_result
):
    worker, service, producer = kafka_delivery
    service.finish.side_effect = [database_error(error_code), finish_result]
    assert await worker.once()
    expected = DeliveryOutcome(receipt={"topic": "result", "partition": 2, "offset": 12})
    claim = service.claim.return_value
    assert [call.args for call in service.finish.await_args_list] == [(claim, expected)] * 2
    producer.send_and_wait.assert_awaited_once()
    service.claim.assert_awaited_once()


@pytest.mark.parametrize("error_code,expected_attempts", [(1205, 3), (1045, 1)])
async def test_confirmation_exhaustion_never_records_target_failure(
    kafka_delivery, error_code, expected_attempts
):
    worker, service, producer = kafka_delivery
    service.finish.side_effect = database_error(error_code)
    with pytest.raises(OperationalError):
        await worker.once()
    assert service.finish.await_count == expected_attempts
    assert all(
        call.args[1].receipt == {"topic": "result", "partition": 2, "offset": 12}
        for call in service.finish.await_args_list
    )
    producer.send_and_wait.assert_awaited_once()


@pytest.mark.parametrize("store_fails", [False, True])
async def test_shutdown_during_confirmation_keeps_receipt_and_propagates_cancel(
    kafka_delivery, store_fails
):
    worker, service, producer = kafka_delivery
    saving, complete = asyncio.Event(), asyncio.Event()

    async def save(claim: DeliveryClaim, outcome: DeliveryOutcome) -> bool:
        saving.set()
        await complete.wait()
        if store_fails:
            raise database_error(1045)
        return True

    service.finish.side_effect = save
    task = asyncio.create_task(worker.once())
    async with asyncio.timeout(2):
        await saving.wait()
        task.cancel()
        complete.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    service.finish.assert_awaited_once()
    assert service.finish.await_args.args[1].receipt == {
        "topic": "result",
        "partition": 2,
        "offset": 12,
    }
    producer.send_and_wait.assert_awaited_once()
