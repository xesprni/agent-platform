"""真实本机Redis/Celery传输返回与观测；随机key前缀不向既有worker队列投递。"""

import asyncio
from urllib.parse import urlsplit

import pytest
from celery import Celery
from test_control_metrics import accepted
from test_control_metrics import isolated_control as isolated_control
from test_core import core as core

from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.worker import celery_app
from agent_platform.entrypoints.worker.dispatch import ControlDispatcher
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.observability.contracts import MetricName

pytestmark = pytest.mark.integration


async def test_real_celery_send_and_receive_keep_call_scope(isolated_control, monkeypatch):
    database, settings, _, metrics, _ = isolated_control
    assert urlsplit(settings.redis_url).hostname in {"127.0.0.1", "::1", "localhost"}
    application = Celery("metric-transport-fixture", broker=settings.redis_url)
    application.conf.update(
        task_ignore_result=True,
        result_backend=None,
        broker_transport_options={
            "global_keyprefix": "metric-fixture-" + new_id() + ":",
            "socket_connect_timeout": 2,
            "socket_timeout": 2,
        },
        broker_connection_timeout=2,
    )
    monkeypatch.setattr(celery_app, "app", application)
    run = await accepted(isolated_control)
    sender = celery_app.CeleryTaskSender()
    try:
        assert (
            await ControlDispatcher(
                RunService(database, settings, metrics=metrics), sender, metrics
            ).dispatch()
            == 1
        )

        def receive():
            with application.connection_for_read() as connection:
                queue = connection.SimpleQueue("rule")
                try:
                    message = queue.get(block=True, timeout=3)
                    assert message.headers["task"] == "agent_platform.scan"
                    assert message.payload[0] == [run.uid]
                    message.ack()
                finally:
                    queue.queue.delete()
                    queue.close()

        await asyncio.wait_for(asyncio.to_thread(receive), timeout=5)
        calls = [
            entry
            for entry in metrics.snapshot().series
            if entry.name == MetricName.BROKER_SEND_CALLS
        ]
        assert (
            len(calls) == 1 and calls[0].labels == ("SCHEDULE", "success") and calls[0].total == 1
        )
        # 指标本身仍叫调用成功，消费证明只属于此测试，不升级成生产durability保证。
        assert (
            await ControlDispatcher(
                RunService(database, settings, metrics=metrics), sender, metrics
            ).dispatch()
            == 0
        )
        assert [
            entry
            for entry in metrics.snapshot().series
            if entry.name == MetricName.BROKER_SEND_CALLS
        ][0].total == 1
    finally:
        application.close()
