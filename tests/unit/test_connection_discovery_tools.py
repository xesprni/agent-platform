"""发现工具的严格边界与探测资源预算；不替代真实MySQL/源端验收。"""

import asyncio
import time

import httpx
import pytest
from pydantic import ValidationError

from agent_platform.adapters.pools.registry import DefaultPoolFactory, PoolResource
from agent_platform.modules.agents.tools.connections import (
    CONNECTION_TOOL_SCHEMAS,
    ConnectionToolPermissions,
    ListConnectionsInput,
)
from agent_platform.modules.agents.tools.connections import (
    TestConnectionInput as ProbeInput,
)
from agent_platform.modules.agents.tools.database_receipts import (
    DATABASE_RECEIPT_TOOL_SCHEMAS,
    ListExecutionReceiptsInput,
)
from agent_platform.modules.connections.inspection import PreparedConnectionInspection
from agent_platform.modules.connections.probe import probe_connection
from agent_platform.modules.connections.schemas import CredentialInput
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError


def snapshot() -> ConnectionSnapshot:
    return ConnectionSnapshot(id="synthetic", revision=1, kind="http", secret_ref="synthetic",
                              config=ConnectionConfig(base_url="http://source.invalid"))


def test_tools_do_not_accept_identity_connection_strings_or_arbitrary_runs():
    assert len(CONNECTION_TOOL_SCHEMAS) == 3 and len(DATABASE_RECEIPT_TOOL_SCHEMAS) == 2
    assert ConnectionToolPermissions.required("connections.test") == (
        Permission.READ, Permission.CONNECTION_MANAGE,
    )
    for schema, value in [
        (ProbeInput, {"connection_id": "c"}),
        (ProbeInput, {"connection_id": "c", "revision": 1, "password": "secret"}),
        (ListConnectionsInput, {"tenant_id": "other"}),
        (ListConnectionsInput, {"limit": 101}),
        (ListExecutionReceiptsInput, {"run_id": "other"}),
    ]:
        with pytest.raises(ValidationError):
            schema.model_validate(value)
    prepared = PreparedConnectionInspection(tenant_id="tenant", snapshot=snapshot(),
        credential_generation=1, credential=CredentialInput(password="synthetic-secret"))
    assert "synthetic-secret" not in repr(prepared)


async def test_pool_creation_is_inside_probe_budget(monkeypatch):
    async def slow_create(self, connection, credential, *, cleanup_deadline=None):
        await asyncio.sleep(1)
        raise AssertionError("超时后不应继续创建")

    monkeypatch.setattr(DefaultPoolFactory, "create", slow_create)
    started = time.monotonic()
    with pytest.raises(DomainError) as failure:
        await probe_connection(snapshot(), CredentialInput(), timeout_seconds=0.04)
    assert failure.value.code == "CONNECTION_TEST_FAILED"
    assert time.monotonic() - started < 0.25


async def test_close_is_bounded_and_cannot_turn_into_passed(monkeypatch):
    closed = asyncio.Event()

    class SlowClose(PoolResource):
        async def close(self) -> None:
            try:
                await asyncio.sleep(1)
            finally:
                await super().close()
                closed.set()

    resource = SlowClose(client=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        base_url="http://source.invalid",
    ))

    async def create(self, connection, credential, *, cleanup_deadline=None):
        return resource

    monkeypatch.setattr(DefaultPoolFactory, "create", create)
    started = time.monotonic()
    with pytest.raises(DomainError) as failure:
        await probe_connection(snapshot(), CredentialInput(), timeout_seconds=0.08)
    assert failure.value.code == "CONNECTION_TEST_FAILED"
    assert closed.is_set() and resource.client.is_closed
    assert time.monotonic() - started < 0.3


async def test_cancellation_propagates_after_resource_is_closed(monkeypatch):
    entered = asyncio.Event()

    async def respond(request):
        entered.set()
        await asyncio.Event().wait()

    resource = PoolResource(client=httpx.AsyncClient(
        transport=httpx.MockTransport(respond), base_url="http://source.invalid",
    ))

    async def create(self, connection, credential, *, cleanup_deadline=None):
        return resource

    monkeypatch.setattr(DefaultPoolFactory, "create", create)
    task = asyncio.create_task(probe_connection(snapshot(), CredentialInput(), timeout_seconds=0.5))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert resource.client.is_closed


@pytest.mark.parametrize("cancelled", [False, True])
async def test_partial_kafka_creation_cleanup_obeys_probe_deadline(monkeypatch, cancelled):
    """真实工厂的启动异常清理也受总预算限制，并保留外部取消语义。"""
    started, cleanup_entered, cleanup_cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class SlowProducer:
        def __init__(self, **options):
            pass

        async def start(self):
            started.set()
            await asyncio.Event().wait()

        async def stop(self):
            cleanup_entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleanup_cancelled.set()

    monkeypatch.setattr("agent_platform.adapters.pools.registry.AIOKafkaProducer", SlowProducer)
    connection = ConnectionSnapshot(id="synthetic-kafka", revision=1, kind="kafka",
        secret_ref="synthetic-kafka", config=ConnectionConfig(kafka_bootstrap_servers=["10.0.0.10:9092"]))
    before = time.monotonic()
    task = asyncio.create_task(probe_connection(connection, CredentialInput(), timeout_seconds=0.08))
    await asyncio.wait_for(started.wait(), 1)
    if cancelled:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(DomainError) as failure:
            await task
        assert failure.value.code == "CONNECTION_TEST_FAILED"
    assert cleanup_entered.is_set() and cleanup_cancelled.is_set()
    assert time.monotonic() - before < 0.3
