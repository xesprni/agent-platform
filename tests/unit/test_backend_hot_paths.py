"""缓存内容身份、授权查询、租约、通知和分区提交边界。"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from aiokafka import TopicPartition
from sqlalchemy.dialects import mysql
from test_managed_kafka_consumer import session_fixture
from test_policy_execution import data_bundle, execution_context

from agent_platform.adapters.agent_runtime.notifications import AgentNotifications
from agent_platform.adapters.connectors.sql import _bounded_query
from agent_platform.adapters.delivery.redis_policy import validate_redis_target
from agent_platform.modules.audit.http_rejection import record_http_rejection
from agent_platform.modules.deliveries.models import DeliveryStatus, ResultDelivery
from agent_platform.modules.deliveries.service import ClaimStatus, DeliveryService
from agent_platform.modules.kafka_triggers.contracts import IngressReceipt, IngressStatus
from agent_platform.modules.messages.contracts import InputRecord
from agent_platform.modules.policies.compiler import PolicyCompiler, content_digest
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import (
    JSON_OBJECT_ADAPTER,
    JSON_OBJECT_LIST_ADAPTER,
    STRING_LIST_ADAPTER,
)


def test_compiler_cache_is_immutable_and_verifies_each_digest():
    snapshot = data_bundle()
    fixed = content_digest(snapshot)
    first = PolicyCompiler().compile_snapshot(snapshot, fixed)
    first.bundle.graph.nodes.clear()
    second = PolicyCompiler().compile_snapshot(snapshot, fixed)
    assert first is second and second.bundle.graph.nodes
    assert PolicyCompiler._compile_fixed.cache_info().maxsize == 64
    snapshot["graph"]["nodes"].clear()
    with pytest.raises(DomainError, match="摘要不一致"):
        PolicyCompiler().compile_snapshot(snapshot, fixed)


def test_read_sql_cache_keeps_budgets_separate():
    sql = "SELECT :subject AS value"
    assert _bounded_query(sql, "mysql", 1).endswith("LIMIT 2")
    assert _bounded_query(sql, "mysql", 10).endswith("LIMIT 11")
    assert _bounded_query.cache_info().maxsize == 512


def test_adapters_and_profile_projection():
    from agent_platform.modules.runs import service

    assert service.JSON_OBJECT_ADAPTER is JSON_OBJECT_ADAPTER
    assert JSON_OBJECT_LIST_ADAPTER.validate_python([{"key": 1}]) == [{"key": 1}]
    assert STRING_LIST_ADAPTER.validate_python(["a"]) == ["a"]
    uid = str(uuid4())
    assert Run(bundle={"profile_id": uid}).agent_profile_ref == uid.replace("-", "")
    assert Run(bundle={"profile_id": "invalid"}).agent_profile_ref == "!"
    assert Run(bundle={}).agent_profile_ref is None
    assert ResultDelivery(target={"destination_id": uid}).destination_uid == uid


async def test_shared_fence_projection_and_rejection(monkeypatch):
    context = execution_context()
    claim = SimpleNamespace(context=context, run_id=context.run_id, internal_id=1, attempt=2)
    now = datetime.now()
    row = Run(
        uid=context.run_id,
        attempt=2,
        attempt_token=context.attempt_token,
        status="RUNNING",
        lease_until=now + timedelta(seconds=2),
    )
    session = AsyncMock()
    session.scalar.return_value = row
    monkeypatch.setattr(
        "agent_platform.modules.runs.service.database_now", AsyncMock(return_value=now)
    )
    await RunService.assert_fenced(session, claim)
    sql = str(session.scalar.await_args.args[0].compile(dialect=mysql.dialect()))
    assert "LOCK IN SHARE MODE" in sql and "run.bundle" not in sql and "run.inputs" not in sql
    row.lease_until = now
    with pytest.raises(DomainError, match="执行令牌已失效"):
        await RunService.assert_fenced(session, claim)


async def test_expired_claim_is_progress_not_empty(monkeypatch):
    session = AsyncMock()
    database = Mock()
    database.sessions.begin.return_value.__aenter__ = AsyncMock(return_value=session)
    database.sessions.begin.return_value.__aexit__ = AsyncMock(return_value=False)
    now = datetime.now()
    row = ResultDelivery(status=DeliveryStatus.PENDING, target={}, expires_at=now)
    session.scalar.side_effect = [row, None]
    monkeypatch.setattr(
        "agent_platform.modules.deliveries.service.database_now", AsyncMock(return_value=now)
    )
    service = DeliveryService(database)
    assert await service.claim(distinguish=True) == ClaimStatus.SKIPPED
    assert row.status == DeliveryStatus.EXPIRED
    assert await service.claim(distinguish=True) == ClaimStatus.EMPTY


async def test_redis_pipeline_cached_per_pool():
    client = Mock()
    pipeline = Mock()
    pipeline.execute = AsyncMock(
        return_value=[{"cluster_enabled": 0}, {"maxmemory_policy": "noeviction"}]
    )
    client.pipeline.return_value.__aenter__ = AsyncMock(return_value=pipeline)
    client.pipeline.return_value.__aexit__ = AsyncMock(return_value=False)
    await asyncio.gather(*(validate_redis_target(client, ttl_seconds=60) for _ in range(4)))
    assert pipeline.execute.await_count == 1
    client.connection_pool = Mock()
    await validate_redis_target(client, ttl_seconds=60)
    assert pipeline.execute.await_count == 2


@pytest.mark.parametrize("fail", [False, True])
async def test_partition_commits_once_only_for_complete_prefix(fail):
    session, _, _, driver = await session_fixture()
    partition = TopicPartition("events", 0)
    driver.batches.append(
        {
            partition: tuple(
                InputRecord(topic="events", partition=0, offset=i, value=b"{}") for i in range(33)
            )
        }
    )
    batches = []

    async def receive(commands):
        batches.append(len(commands))
        if fail and len(batches) == 2:
            raise OSError()
        return (IngressReceipt(status=IngressStatus.STORED),) * len(commands)

    session.ingress = SimpleNamespace(receive_batch=receive)
    if fail:
        with pytest.raises(OSError):
            await session.poll_once()
        assert driver.commits == [] and driver.seeks == [(partition, 0)]
    else:
        assert await session.poll_once() == 33
        assert driver.commits == [{partition: 33}]
    assert batches == [32, 1]


async def test_subscription_cleanup_on_disconnect_and_fallback():
    events = AgentNotifications(
        SimpleNamespace(
            redis_url="redis://localhost",
            agent_notify_connections=1,
            agent_notify_timeout_seconds=0.1,
        )
    )
    await events.close()
    source = AsyncMock()
    events.client = Mock()
    events.client.pubsub.return_value = source
    source.subscribe.side_effect = OSError()
    async with events.subscribe("run") as wake:
        assert not await wake.wait(0)
    source.aclose.assert_awaited_once()
    source.subscribe.side_effect = None
    with pytest.raises(asyncio.CancelledError):
        async with events.subscribe("run"):
            raise asyncio.CancelledError()
    assert source.aclose.await_count == 2


async def test_anonymous_rejection_uses_structured_log(monkeypatch):
    event = Mock()
    monkeypatch.setattr("agent_platform.modules.audit.http_rejection.write_event", event)
    database = Mock()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(database=database)),
        state=SimpleNamespace(),
        headers={},
        cookies={},
        method="GET",
        url=SimpleNamespace(path="/missing"),
    )
    await record_http_rejection(request, 404, "NOT_FOUND")
    database.sessions.begin.assert_not_called()
    assert event.call_args.args[1] == "security.http.rejected"
