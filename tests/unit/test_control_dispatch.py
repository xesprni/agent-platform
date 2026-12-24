"""控制发送结果口径：正常返回不等于持久确认，失败与取消也要保留调用观测。"""

import asyncio
from collections.abc import AsyncGenerator

import pytest

from agent_platform.entrypoints.worker.dispatch import ControlDispatcher
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics


class Runs:
    async def dispatchable(self, *, kind):
        return ["fixture-run"] if kind == "RULE" else []


@pytest.mark.parametrize("result", ["success", "error", "cancelled"])
async def test_send_call_outcomes_are_explicit_and_exception_body_is_not_recorded(result):
    class Sender:
        async def send(self, kind, run_id):
            if result == "error":
                raise OSError("secret-broker-url")
            if result == "cancelled":
                raise asyncio.CancelledError()

    metrics = ProcessMetrics(role=ProcessRole.CONTROL, instrumented=frozenset(MetricName))
    dispatcher = ControlDispatcher(Runs(), Sender(), metrics)
    if result == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await dispatcher.dispatch()
    else:
        assert await dispatcher.dispatch() == (1 if result == "success" else 0)
    entries = metrics.snapshot().series
    assert {entry.name for entry in entries} == {
        MetricName.BROKER_SEND_CALLS,
        MetricName.BROKER_SEND_SECONDS,
    }
    assert all(entry.labels == ("RULE", result) and entry.count == 1 for entry in entries)
    assert "secret" not in metrics.snapshot().model_dump_json()


@pytest.mark.parametrize("failure", ["error", "timeout"])
async def test_failed_queue_observation_does_not_block_control_dispatch(
    monkeypatch, caplog, failure
):
    """采样属于诊断副作用，失败不能取消同轮已接受业务的补投。"""
    from types import SimpleNamespace

    from agent_platform.entrypoints.worker import celery_app

    metrics = ProcessMetrics(role=ProcessRole.CONTROL, instrumented=frozenset(MetricName))

    class Service(Runs):
        def __init__(self, *args, **kwargs):
            pass

        async def recover_due(self):
            return 0

        async def mark_recovery_pending(self):
            return 0

        async def tick(self):
            return 0

        async def reconcile(self):
            return None

        async def reconcile_terminal(self):
            return 0

    class Process:
        settings = SimpleNamespace(dispatch_retry_seconds=15)
        queue_sample_next_at = 0.0

        async def resources(self):
            return object(), SimpleNamespace(metrics=metrics)

        async def agent_persistence(self):
            raise RuntimeError("private-persistence")

    class BrokenSampler:
        def __init__(self, *args):
            pass

        async def sample(self):
            samples.append(True)
            try:
                if failure == "timeout":
                    await asyncio.Event().wait()
                raise OSError("private-database")
            finally:
                closed.append(True)

    sent = []
    samples = []
    closed = []

    class Sender:
        async def send(self, kind, run_id):
            sent.append((kind, run_id))

    async def cleanup(worker):
        return {}

    process = Process()
    monkeypatch.setattr(celery_app, "process", lambda: process)
    monkeypatch.setattr(celery_app.options, "queue_sample_timeout_seconds", 0.1)
    for name in ("RunService", "ScheduleService", "ConversationService"):
        monkeypatch.setattr(celery_app, name, Service)
    monkeypatch.setattr("agent_platform.modules.bots.collaboration.Collaboration", Service)
    monkeypatch.setattr(celery_app, "RunQueueSampler", BrokenSampler)
    monkeypatch.setattr(celery_app, "CeleryTaskSender", Sender)
    monkeypatch.setattr(celery_app, "_cleanup_memory", cleanup)
    result = await celery_app._control_tick()
    assert result["dispatched"] == 1 and sent == [("RULE", "fixture-run")]
    assert "mirror_synced" not in result and not hasattr(celery_app, "GitMirrorService")
    assert closed == [True]
    # 失败也受采样周期约束，下一 tick 仍派发但不重复采样。
    result = await celery_app._control_tick()
    assert result["dispatched"] == 1 and len(sent) == 2 and samples == [True]
    assert "private" not in caplog.text
    assert not any(
        entry.name == MetricName.READY_UNCLAIMED_SAMPLE for entry in metrics.snapshot().series
    )


@pytest.mark.parametrize(
    "values",
    [
        {"queue_sample_interval_seconds": 4},
        {"queue_sample_interval_seconds": 301},
        {"queue_sample_timeout_seconds": 0},
        {"queue_sample_timeout_seconds": 6},
    ],
)
def test_queue_sample_options_reject_unbounded_or_invalid_budgets(values):
    """观测周期和总预算以秒配置，输入边界拒绝不受控的等待或高频采样。"""
    from pydantic import ValidationError

    from agent_platform.entrypoints.worker.celery_app import WorkerOptions

    with pytest.raises(ValidationError):
        WorkerOptions(_env_file=None, **values)


async def test_cancelled_queue_query_releases_session_without_refreshing_existing_gauge():
    """使用真实 sampler 的取消路径，旧样本时间和值必须原样保留。"""
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime

    from agent_platform.modules.runs.queue_metrics import QueueSamplingOptions, RunQueueSampler
    from agent_platform.shared.observability.contracts import (
        Observation,
        Outcome,
        RunKind,
        RunLabels,
    )

    query_started = asyncio.Event()
    closed = []

    class Session:
        calls = 0

        async def execute(self, statement):
            self.calls += 1
            if self.calls == 1:
                return ClockResult()
            query_started.set()
            await asyncio.Event().wait()

    class ClockResult:
        def scalar_one(self):
            return datetime.now(UTC).replace(tzinfo=None)

    class Database:
        @asynccontextmanager
        async def sessions(self) -> AsyncGenerator[Session, None]:
            try:
                yield Session()
            finally:
                closed.append(True)

    metrics = ProcessMetrics(role=ProcessRole.CONTROL, instrumented=frozenset(MetricName))
    metrics.observe(
        Observation(
            name=MetricName.READY_UNCLAIMED_SAMPLE,
            labels=RunLabels(run_kind=RunKind.RULE, outcome=Outcome.UNKNOWN),
            value=7,
        )
    )
    before = metrics.snapshot().series
    task = asyncio.create_task(
        RunQueueSampler(Database(), metrics, QueueSamplingOptions()).sample()
    )
    await query_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == [True]
    assert metrics.snapshot().series == before
