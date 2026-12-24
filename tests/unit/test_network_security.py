"""出站目标与受控 CA 文件边界回归。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from aiokafka.client import AIOKafkaClient
from aiokafka.structs import BrokerMetadata

import agent_platform.adapters.agent_runtime.mcp as mcp_module
from agent_platform.adapters.agent_runtime.mcp import (
    MCPRemoteClient,
    _PinnedHTTPTransport,
    _secure_mcp_http_client_factory,
)
from agent_platform.adapters.kafka.pinned_client import PinnedKafkaClient, pin_kafka_client
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import (
    PinnedHTTPTransport,
    resolve_trusted_ca_file,
    validate_resolved_host,
    validate_resolved_target,
)


@pytest.mark.asyncio
async def test_mcp_literal_private_target_is_rejected() -> None:
    with pytest.raises(DomainError, match="受限制") as error:
        await MCPRemoteClient(
            {"url": "http://127.0.0.1:8080/mcp", "transport": "streamable_http", "allowed_tools": []},
            {},
        ).list_tools()
    assert error.value.code == "SSRF_BLOCKED"


@pytest.mark.asyncio
async def test_resolved_private_target_is_allowed_by_address_class(monkeypatch: pytest.MonkeyPatch) -> None:
    def getaddrinfo(*args, **kwargs):
        return [(2, 1, 6, "", ("10.0.0.8", 443))]

    monkeypatch.setattr("agent_platform.shared.network.socket.getaddrinfo", getaddrinfo)
    addresses = await validate_resolved_target("https://service.example/mcp")
    assert addresses == ("10.0.0.8",)


@pytest.mark.parametrize(
    "host",
    [
        "10.0.0.10",
        "172.16.12.4",
        "192.168.40.7",
        "198.18.0.10",
        "fd12:3456:789a::7",
        "100.64.0.1",
    ],
)
def test_controlled_non_public_private_addresses_are_allowed(host: str) -> None:
    from agent_platform.shared.network import validate_literal_host

    validate_literal_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "169.254.1.1",
        "169.254.169.254",
        "100.100.100.200",
        "metadata.google.internal.",
        "INSTANCE-DATA.EC2.INTERNAL",
        "metadata.tencentyun.com",
        "metadata.aliyun.com",
        "64:ff9b::1",
        "64:ff9b:1::1",
        "0.5.6.7",
        "::1",
        "fe80::1",
        "fd00:ec2::254",
        "0.0.0.0",
        "255.255.255.255",
        "224.0.0.1",
        "192.0.0.1",
        "192.0.2.1",
        "2001:db8::1",
    ],
)
def test_special_use_and_dangerous_addresses_remain_blocked(host: str) -> None:
    from agent_platform.shared.network import validate_literal_host

    with pytest.raises(DomainError) as error:
        validate_literal_host(host)
    assert error.value.code == "SSRF_BLOCKED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "resolved"),
    [
        ("broker-1.test", "198.18.0.10"),
        ("broker-2.test", "198.18.0.11"),
        ("broker-3.test", "198.18.0.12"),
    ],
)
async def test_kafka_benchmark_private_bootstrap_addresses_are_allowed(
    monkeypatch: pytest.MonkeyPatch, host: str, resolved: str
) -> None:
    def getaddrinfo(*args: object, **kwargs: object):
        return [(2, 1, 6, "", (resolved, 9092))]

    monkeypatch.setattr("agent_platform.shared.network.socket.getaddrinfo", getaddrinfo)
    assert await validate_resolved_host(host, 9092) == (resolved,)


def test_ca_file_must_be_realpath_inside_trusted_directory(tmp_path: Path) -> None:
    root = tmp_path / "ca"
    root.mkdir()
    certificate = root / "service.pem"
    certificate.write_text("synthetic", encoding="utf-8")
    assert resolve_trusted_ca_file(str(certificate), str(root)) == str(certificate)
    with pytest.raises(ValueError, match="绝对路径"):
        resolve_trusted_ca_file("service.pem", str(root))
    outside = tmp_path / "outside.pem"
    outside.write_text("synthetic", encoding="utf-8")
    link = root / "link.pem"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="目录内"):
        resolve_trusted_ca_file(str(link), str(root))


def test_mcp_http_client_factory_disables_proxy_and_redirects() -> None:
    client = _secure_mcp_http_client_factory()
    try:
        assert client.follow_redirects is False
        assert client._trust_env is False
    finally:
        import asyncio

        asyncio.run(client.aclose())


def test_mcp_pinned_transport_disables_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeTransport:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("agent_platform.adapters.agent_runtime.mcp.httpx.AsyncHTTPTransport", FakeTransport)
    _PinnedHTTPTransport("service.example")
    assert captured["trust_env"] is False


@pytest.mark.asyncio
async def test_mcp_pinned_transport_rewrites_dial_target_but_keeps_origin() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, request=request)

    transport = _PinnedHTTPTransport(
        "mcp.example", ("203.0.113.18",), httpx.MockTransport(respond)
    )
    request = httpx.Request("GET", "https://mcp.example/messages/42")
    response = await transport.handle_async_request(request)
    assert response.status_code == 200
    assert seen[0].url.host == "203.0.113.18"
    assert seen[0].headers["host"] == "mcp.example"
    assert seen[0].extensions["sni_hostname"] == "mcp.example"
    await transport.aclose()


@pytest.mark.asyncio
async def test_mcp_sse_passes_original_origin_to_sdk_for_absolute_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, str] = {}

    async def resolve(url: str, *, allowlist: tuple[str, ...]) -> tuple[str, ...]:
        assert allowlist == ()
        return ("8.8.8.8",)

    class FakeSSE:
        async def __aenter__(self):
            return object(), object()

        async def __aexit__(self, *args: object) -> None:
            return None

    def fake_sse(url: str, **kwargs: object) -> FakeSSE:
        seen["url"] = url
        return FakeSSE()

    class FakeSession:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def initialize(self) -> None:
            return None

    monkeypatch.setattr(mcp_module, "validate_resolved_target", resolve)
    monkeypatch.setattr(mcp_module, "sse_client", fake_sse)
    monkeypatch.setattr(mcp_module, "ClientSession", FakeSession)
    remote = MCPRemoteClient(
        {
            "url": "https://mcp.example/sse",
            "transport": "sse",
            "allowed_tools": [],
        },
        {},
    )
    async with remote.session():
        pass
    assert seen["url"] == "https://mcp.example/sse"

@pytest.mark.asyncio
async def test_allowlist_requires_all_resolved_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    def getaddrinfo(*args, **kwargs):
        return [
            (2, 1, 6, "", ("10.0.0.8", 443)),
            (2, 1, 6, "", ("169.254.169.254", 443)),
        ]

    monkeypatch.setattr("agent_platform.shared.network.socket.getaddrinfo", getaddrinfo)
    with pytest.raises(DomainError, match="受限制"):
        await validate_resolved_target("https://service.example/mcp", allowlist=("10.0.0.0/8",))


@pytest.mark.asyncio
async def test_hostname_allowlist_does_not_bypass_dns_rebinding(monkeypatch: pytest.MonkeyPatch) -> None:
    def getaddrinfo(*args: object, **kwargs: object):
        return [(2, 1, 6, "", ("169.254.169.254", 443))]

    monkeypatch.setattr("agent_platform.shared.network.socket.getaddrinfo", getaddrinfo)
    with pytest.raises(DomainError, match="受限制"):
        await validate_resolved_target(
            "https://service.example/mcp", allowlist=("service.example",)
        )


@pytest.mark.parametrize("host", ["2130706433", "0x7f000001", "127.1"])
def test_legacy_literal_ip_spellings_are_rejected(host: str) -> None:
    from agent_platform.shared.network import validate_literal_host

    with pytest.raises(DomainError, match="文字IP"):
        validate_literal_host(host)


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "[::1]"])
def test_localhost_spellings_are_rejected_without_explicit_allowlist(host: str) -> None:
    from agent_platform.shared.network import validate_literal_host

    with pytest.raises(DomainError, match="受限制"):
        validate_literal_host(host)


@pytest.mark.parametrize("host", ["cafe.de", "dead.beef", "ab.cd"])
def test_hex_looking_dns_names_are_not_misclassified(host: str) -> None:
    from agent_platform.shared.network import validate_literal_host

    validate_literal_host(host)


@pytest.mark.asyncio
async def test_pinned_transport_uses_checked_ip_without_second_dns_lookup() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, request=request)

    transport = PinnedHTTPTransport(
        {"service.example": ("203.0.113.9",)}, transport=httpx.MockTransport(respond)
    )
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get("https://service.example/status?ready=1")
    assert response.status_code == 200
    assert seen[0].url.host == "203.0.113.9"
    assert seen[0].headers["host"] == "service.example"
    assert seen[0].extensions["sni_hostname"] == "service.example"


@pytest.mark.asyncio
async def test_pinned_transport_preserves_sni_after_sdk_rewrites_to_ip() -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, request=request)

    transport = PinnedHTTPTransport({}, transport=httpx.MockTransport(respond))
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get(
            "https://203.0.113.9/status",
            headers={"Host": "service.example:8443"},
        )
    assert response.status_code == 200
    assert seen[0].extensions["sni_hostname"] == "service.example"


@pytest.mark.asyncio
async def test_kafka_metadata_broker_keeps_hostname_for_tls_sni(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host, port, *, allowlist):
        assert host == "broker.internal" and port == 9092 and allowlist == ()
        return ("203.0.113.44",)

    monkeypatch.setattr(
        "agent_platform.adapters.kafka.pinned_client.validate_resolved_host", resolve
    )
    client = AIOKafkaClient(bootstrap_servers=["203.0.113.44:9092"])
    pin_kafka_client(client, ())
    assert isinstance(client, PinnedKafkaClient)
    client.cluster._brokers[7] = BrokerMetadata(7, "broker.internal", 9092, None)
    await client._pin_broker(7)
    assert client.cluster.broker_metadata(7).host == "broker.internal"
    await client.close()


@pytest.mark.asyncio
async def test_pinned_resolver_validates_sockaddr_without_replacing_tls_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_platform.shared.network import outbound_dns_policy

    loop = asyncio.get_running_loop()
    original = loop.getaddrinfo

    async def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "127.0.0.1":
            return [(2, 1, 6, "", ("127.0.0.1", port))]
        return [(2, 1, 6, "", ("8.8.8.8", port))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    with outbound_dns_policy(()):
        records = await loop.getaddrinfo("broker.internal", 443, type=2)
        assert records[0][4][0] == "8.8.8.8"
    # 上下文之外（如平台自身 MySQL 连接到 127.0.0.1）不受出站策略干扰。
    internal_records = await loop.getaddrinfo("127.0.0.1", 3306, type=2)
    assert internal_records[0][4][0] == "127.0.0.1"
    assert loop.getaddrinfo is not original


@pytest.mark.asyncio
async def test_model_catalog_probe_uses_the_validated_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    async def resolve(url, *, allowlist):
        assert url == "https://model.example/v1" and allowlist == ()
        return ("203.0.113.55",)

    class Response:
        def raise_for_status(self) -> None:
            return None

        async def aiter_bytes(self):
            yield b'{"data": [{"id": "model-a"}]}'

    class Stream:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, *args):
            return None

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def stream(self, method, url, *, headers, extensions):
            captured.update(method=method, url=url, headers=headers, extensions=extensions)
            return Stream()

    monkeypatch.setattr("agent_platform.modules.agents.assets.validate_resolved_target", resolve)
    monkeypatch.setattr("agent_platform.modules.agents.assets.httpx.AsyncClient", lambda **_: Client())
    service = AgentAssetService.__new__(AgentAssetService)
    service.session = SimpleNamespace(rollback=AsyncMock())
    service.settings = SimpleNamespace(outbound_host_allowlist=())
    service.get = AsyncMock(return_value=object())
    service.revision = AsyncMock(return_value=SimpleNamespace(config={"base_url": "https://model.example/v1"}))
    service.credential = AsyncMock(return_value={"api_key": "synthetic"})
    actor = Actor(
        internal_id=1,
        id="service",
        tenant_id="tenant",
        username="test",
        kind="service",
        permissions=frozenset({Permission.CONNECTION_MANAGE}),
    )

    result = await service.test_model("asset", actor)

    assert result["model_ids"] == ["model-a"]
    assert captured["method"] == "GET"
    assert captured["url"] == "https://203.0.113.55/v1/models"
    assert captured["headers"]["Host"] == "model.example"
    assert captured["extensions"]["sni_hostname"] == "model.example"
