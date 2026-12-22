"""真实本机 MySQL 驱动经 TCP 故障代理验证超时、断线和取消后的协议恢复。"""

from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import make_url

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.sql import SQLConnector
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolRegistry
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


class FaultProxy:
    """只代理测试进程到显式本机 MySQL，不发管理SQL，不中断真实服务或其他连接。"""

    def __init__(self, host, port):
        self.host, self.port = host, port
        self.mode = "pass"
        self.response = asyncio.Event()
        self.release = asyncio.Event()
        self.handlers = set()

    async def accept(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        upstream_writer = None
        pumps = []
        try:
            upstream_reader, upstream_writer = await asyncio.open_connection(self.host, self.port)

            async def pump(source, target, responses=False):
                while chunk := await source.read(65536):
                    if responses and self.mode != "pass":
                        self.response.set()
                        if self.mode == "disconnect":
                            return
                        await self.release.wait()
                    target.write(chunk)
                    await target.drain()

            pumps = [
                asyncio.create_task(pump(reader, upstream_writer)),
                asyncio.create_task(pump(upstream_reader, writer, True)),
            ]
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pump_task in pumps:
                pump_task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            writer.close()
            if upstream_writer is not None:
                upstream_writer.close()
                with suppress(ConnectionError):
                    await upstream_writer.wait_closed()
            with suppress(ConnectionError):
                await writer.wait_closed()
            self.handlers.discard(task)

    async def close(self):
        self.release.set()
        for task in tuple(self.handlers):
            task.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)


@pytest.fixture
async def driver():
    url = make_url(Settings().database_url)
    assert (
        url.host == "127.0.0.1" and url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port
    ), "只允许明确授权的本机隔离 MySQL"
    proxy = FaultProxy(url.host, url.port)
    server = await asyncio.start_server(proxy.accept, "127.0.0.1", 0)

    class Credentials:
        async def resolve(self, connection, context):
            return Credential(generation="test", username=url.username, password=url.password)

    # The test proxy is an explicitly authorized local endpoint. Production
    # defaults remain fail-closed when no outbound allowlist is configured.
    pools = PoolRegistry(Credentials(), factory=DefaultPoolFactory(allowed_hosts=("127.0.0.1",)))
    source = ConnectionSnapshot(
        id="fault-proxy",
        revision=1,
        kind="sql",
        config=ConnectionConfig(
            host="127.0.0.1",
            port=server.sockets[0].getsockname()[1],
            database=url.database,
            tls=False,
            pool_pre_ping=False,
            pool_size=1,
            drain_timeout_seconds=0.03,
        ),
    )
    context = ExecutionContext(
        tenant_id="isolated-driver-test",
        actor_id="test",
        run_id="test",
        attempt_token="test",
        as_of_time=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(seconds=10),
    )
    try:
        yield SQLConnector(pools), pools, source, context, proxy
    finally:
        await pools.close()
        server.close()
        await server.wait_closed()
        await proxy.close()


async def healthy(connector, source, context):
    result = await connector.query(source, QueryRequest(sql="SELECT 7 AS marker"), context)
    assert result.value["rows"] == [{"marker": 7}]


async def test_real_mysql_driver_error_is_permanent_and_connection_recovers(driver):
    connector, pools, source, context, _ = driver
    with pytest.raises(DomainError) as failure:
        await connector.query(source, QueryRequest(sql="SELECT missing_b4_test_column"), context)
    assert failure.value.code == "SQL_SOURCE_REJECTED"
    assert "missing_b4" not in str(failure.value)
    await healthy(connector, source, context)
    assert pools.metrics()["leases"] == 0


async def test_real_mysql_timeout_discards_blocked_protocol_and_next_query_succeeds(driver):
    connector, pools, source, context, proxy = driver
    await healthy(connector, source, context)
    proxy.mode = "block"
    task = asyncio.create_task(
        connector.query(
            source, QueryRequest(sql="SELECT 8 AS marker", timeout_seconds=0.1), context
        )
    )
    await asyncio.wait_for(proxy.response.wait(), 1)
    with pytest.raises(DomainError) as timeout:
        await task
    assert timeout.value.code == "QUERY_TIMEOUT"
    proxy.mode = "pass"
    proxy.release.set()
    await healthy(connector, source, context)
    assert pools.metrics()["leases"] == 0


async def test_real_mysql_disconnect_is_retryable_and_drain_cancels_only_own_io(driver):
    connector, pools, source, context, proxy = driver
    await healthy(connector, source, context)
    proxy.mode = "disconnect"
    with pytest.raises(DomainError) as disconnected:
        await connector.query(source, QueryRequest(sql="SELECT 8 AS marker"), context)
    assert disconnected.value.code == "SOURCE_UNAVAILABLE"
    proxy.mode = "pass"
    await healthy(connector, source, context)
    proxy.response.clear()
    proxy.mode = "block"
    task = asyncio.create_task(
        connector.query(source, QueryRequest(sql="SELECT 9 AS marker"), context)
    )
    await asyncio.wait_for(proxy.response.wait(), 1)
    await pools.drain(context.tenant_id, source.id)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert pools.metrics()["leases"] == 0 and pools.metrics()["capacity"] == 0
    proxy.mode = "pass"
    proxy.release.set()
    await healthy(connector, source, context)
