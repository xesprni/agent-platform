"""HTTP 失败分类测试：真实 httpx 响应解析，传输替身只注入确定异常。"""

import errno
import socket
import ssl

import httpx
import pytest
from test_connectors_pools import Credentials, Factory, connection, context

from agent_platform.adapters.connectors.base import FetchRequest
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.policies.schemas import DataOperation
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.errors import ExecutionFailurePolicy


async def fetch_failure(handler) -> DomainError:
    """保证错误路径同样释放池，正文/URL/异常秘密不得进入公开错误。"""
    pools = PoolRegistry(Credentials(), factory=Factory(handler))
    try:
        with pytest.raises(DomainError) as caught:
            await HTTPConnector(pools).fetch(
                FetchRequest(
                    connection=connection(),
                    operation=DataOperation(connection_ref="source", path="/secret-endpoint"),
                    parameters={"secret-query": "secret-value"},
                ),
                context(),
            )
        error = caught.value
        assert "secret" not in str(error)
        assert "source.test" not in error.message
        return error
    finally:
        await pools.close()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 405, 409, 422, 501, 505, 507])
async def test_permanent_status_is_not_retryable(status: int) -> None:
    error = await fetch_failure(lambda request: httpx.Response(status, text="secret-body"))
    assert error.code == "HTTP_SOURCE_REJECTED"
    assert error.code not in ExecutionFailurePolicy.RETRYABLE_CODES


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
async def test_explicit_temporary_status_is_retryable(status: int) -> None:
    error = await fetch_failure(lambda request: httpx.Response(status, text="secret-body"))
    assert error.code == "SOURCE_UNAVAILABLE"
    assert error.code in ExecutionFailurePolicy.RETRYABLE_CODES


@pytest.mark.parametrize(
    ("exception_type", "cause", "expected"),
    [
        (
            httpx.ConnectError,
            ConnectionRefusedError(errno.ECONNREFUSED, "secret"),
            "SOURCE_UNAVAILABLE",
        ),
        (httpx.ReadError, ConnectionResetError(errno.ECONNRESET, "secret"), "SOURCE_UNAVAILABLE"),
        (httpx.WriteError, BrokenPipeError(errno.EPIPE, "secret"), "SOURCE_UNAVAILABLE"),
        (httpx.ConnectError, socket.gaierror(socket.EAI_AGAIN, "secret"), "SOURCE_UNAVAILABLE"),
        (httpx.ConnectError, socket.gaierror(socket.EAI_NONAME, "secret"), "HTTP_TRANSPORT_ERROR"),
        (httpx.ConnectError, ssl.SSLCertVerificationError(1, "secret"), "HTTP_TRANSPORT_ERROR"),
        (httpx.ConnectError, None, "HTTP_TRANSPORT_ERROR"),
        (httpx.RemoteProtocolError, None, "HTTP_TRANSPORT_ERROR"),
        (httpx.LocalProtocolError, None, "HTTP_TRANSPORT_ERROR"),
        (httpx.UnsupportedProtocol, None, "HTTP_TRANSPORT_ERROR"),
        (httpx.ReadTimeout, None, "QUERY_TIMEOUT"),
        (httpx.ConnectTimeout, None, "QUERY_TIMEOUT"),
        (httpx.PoolTimeout, None, "QUERY_TIMEOUT"),
    ],
)
async def test_transport_errors_use_types_and_cause_codes(exception_type, cause, expected) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise exception_type("secret transport detail", request=request) from cause

    error = await fetch_failure(fail)
    assert error.code == expected


async def test_invalid_json_is_permanent() -> None:
    error = await fetch_failure(lambda request: httpx.Response(200, text="secret-invalid-json"))
    assert error.code == "INVALID_SOURCE_RESPONSE"
    assert error.code not in ExecutionFailurePolicy.RETRYABLE_CODES
