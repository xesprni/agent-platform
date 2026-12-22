"""本机真实 TCP/HTTP 验证状态分类、连接拒绝及失败后的池租约释放。"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.adapters.connectors.base import FetchRequest
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolRegistry
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


class PublicFixtureCredentials:
    """仅用于本机合成 HTTP，不读取部署密钥。"""

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        return Credential(generation="synthetic")


async def test_real_http_status_and_connection_refusal() -> None:
    """使用默认生产 PoolFactory/httpx/httpcore，验证异常包装保留实际 errno。"""

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            status = int(headers.split(b" ")[1].strip(b"/"))
            body = b'{"secret":"source-only"}'
            writer.write(
                f"HTTP/1.1 {status} Fixture\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(respond, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    connection = ConnectionSnapshot.model_validate(
        {
            "id": "local-http-errors",
            "revision": 1,
            "kind": "http",
            "config": {"base_url": f"http://127.0.0.1:{port}", "tls": False},
        }
    )
    context = ExecutionContext(
        tenant_id="test-http",
        actor_id="test-http",
        run_id="test-http",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime.now(UTC),
        attempt_token="test-http",
    )
    pools = PoolRegistry(
        PublicFixtureCredentials(), factory=DefaultPoolFactory(allowed_hosts=("127.0.0.1",))
    )
    connector = HTTPConnector(pools)
    try:
        for status, expected in [
            (401, "HTTP_SOURCE_REJECTED"),
            (429, "SOURCE_UNAVAILABLE"),
            (501, "HTTP_SOURCE_REJECTED"),
            (503, "SOURCE_UNAVAILABLE"),
        ]:
            with pytest.raises(DomainError) as caught:
                await connector.fetch(
                    FetchRequest(
                        connection=connection,
                        operation=DataOperation(connection_ref=connection.id, path=f"/{status}"),
                        parameters={},
                    ),
                    context,
                )
            assert caught.value.code == expected
            assert "secret" not in str(caught.value)
            assert pools.metrics()["leases"] == 0
        server.close()
        await server.wait_closed()
        with pytest.raises(DomainError) as refused:
            await connector.fetch(
                FetchRequest(
                    connection=connection,
                    operation=DataOperation(connection_ref=connection.id, path="/200"),
                    parameters={},
                ),
                context,
            )
        assert refused.value.code == "SOURCE_UNAVAILABLE"
        assert pools.metrics()["leases"] == 0
    finally:
        server.close()
        await server.wait_closed()
        await pools.close()
