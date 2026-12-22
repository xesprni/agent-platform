"""真实生命周期与连接租约窄接入；网络替身只验证池计时及取消，不冒充驱动集成。"""

import asyncio

import pytest
from test_connectors_pools import Credentials, Factory, connection, context

from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.emitter import MetricsEmitter
from agent_platform.shared.observability.export import SnapshotMerger
from agent_platform.shared.observability.registry import ProcessMetrics


def recorder():
    return ProcessMetrics(role=ProcessRole.EMBEDDED, instrumented=frozenset(MetricName))


async def test_periodic_final_export_and_failed_sink_are_isolated():
    metrics = recorder()
    lines = []
    ready = asyncio.Event()
    loop = asyncio.get_running_loop()

    def sink(line):
        lines.append(line)
        loop.call_soon_threadsafe(ready.set)

    emitter = MetricsEmitter(metrics, interval_seconds=0.01, sink=sink)
    emitter.start()
    emitter.start()
    await asyncio.wait_for(ready.wait(), timeout=2)
    before = len(lines)
    await emitter.close()
    assert len(lines) > before
    final = len(lines)
    await emitter.close()
    assert len(lines) == final
    merger = SnapshotMerger()
    for line in lines:
        merger.consume(line)
    assert merger.report().instances == 1
    with pytest.raises(RuntimeError):
        emitter.start()

    def broken_sink(line):
        raise RuntimeError("credential-should-not-be-logged")

    broken = MetricsEmitter(metrics, interval_seconds=1, sink=broken_sink)
    broken.start()
    await broken.close()
    assert broken.failed_exports == 1
    assert metrics.snapshot().diagnostics.export_failures == 1


async def test_pool_wait_timeout_cancel_and_source_results_have_distinct_counts():
    metrics = recorder()
    pools = PoolRegistry(Credentials(), factory=Factory(), metrics=metrics)
    source = connection(pool_timeout=0.02)
    try:
        async with pools.lease(source, context()):
            with pytest.raises(DomainError) as error:
                async with pools.lease(source, context()):
                    pytest.fail("不应取得满池租约")
            assert error.value.code == "POOL_TIMEOUT"

            waiting_started = asyncio.Event()

            async def waiting():
                waiting_started.set()
                async with pools.lease(source, context()):
                    pytest.fail("取消等待不可进入源调用")

            task = asyncio.create_task(waiting())
            await asyncio.wait_for(waiting_started.wait(), timeout=1)
            assert pools.metrics()["waiting"] == 1
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        with pytest.raises(ValueError):
            async with pools.lease(source, context()):
                raise ValueError("query-secret")
        active = asyncio.Event()

        async def consuming():
            async with pools.lease(source, context()):
                active.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(consuming())
        await asyncio.wait_for(active.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        snapshot = metrics.snapshot()
        source_counts = {
            s.labels[-1]: s.total for s in snapshot.series if s.name == MetricName.SOURCE_CALLS
        }
        assert source_counts == {"success": 1, "error": 1, "cancelled": 1}
        waits = {
            s.labels[-1]: s.count for s in snapshot.series if s.name == MetricName.POOL_WAIT_SECONDS
        }
        assert waits == {"success": 3, "timeout": 1, "cancelled": 1}
        assert pools.metrics()["leases"] == 0
        assert "query-secret" not in snapshot.model_dump_json()
    finally:
        await pools.close()
