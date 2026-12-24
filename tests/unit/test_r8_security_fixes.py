"""R8 高优先级安全修复回归：TLS SNI、Kafka 元数据、WebSocket、凭据绑定、MCP SSE 同源与 IPv6。"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import ssl
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from aiokafka.client import AIOKafkaClient
from aiokafka.cluster import ClusterMetadata
from aiokafka.structs import BrokerMetadata
from cryptography.fernet import Fernet
from pydantic import SecretStr

import agent_platform.adapters.agent_runtime.mcp as mcp_module
import agent_platform.adapters.delivery.web_sinks as web_sinks_module
from agent_platform.adapters.agent_runtime.mcp import (
    MCPRemoteClient,
    _PinnedHTTPTransport,
    _SSEOriginGuardStream,
    _url_origin,
)
from agent_platform.adapters.delivery.sinks import SinkRequest
from agent_platform.adapters.delivery.web_sinks import WebSocketPushSink
from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_driver import KafkaConsumerDriver
from agent_platform.adapters.kafka.pinned_client import PinnedKafkaClient, pin_kafka_client
from agent_platform.adapters.pools.registry import (
    Credential,
    DefaultPoolFactory,
    PoolResource,
    _GuardedRedisConnection,
    _GuardedRedisSSLConnection,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.connections.schemas import CredentialInput, ReviseConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.destination_schemas import (
    DestinationAuth,
    DestinationConfiguration,
)
from agent_platform.modules.deliveries.destinations import DeliveryDestinationService
from agent_platform.modules.deliveries.models import DeliveryStatus
from agent_platform.modules.deliveries.service import DeliveryDefaults, DeliveryService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.kafka_triggers.contracts import InitialPosition, SubscriptionRuntime
from agent_platform.modules.kafka_triggers.direct_schemas import (
    KafkaConnectionInput,
    UpdateDirectTopicCommand,
)
from agent_platform.modules.kafka_triggers.direct_service import DirectKafkaTopicService
from agent_platform.modules.kafka_triggers.schemas import PreviewMessageRoute
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import (
    _ACTIVE_OUTBOUND_ALLOWLIST,
    _allowlisted,
    format_host_header,
    format_host_port,
    outbound_dns_policy,
    parse_host_port,
    pin_resolved_url,
    validate_literal_host,
    validate_resolved_host,
)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        secret_key=SecretStr("r8-unit-test-secret-key-at-least-32-chars"),
        credential_key=SecretStr(Fernet.generate_key().decode()),
    )


def _actor() -> Actor:
    return Actor(
        internal_id=1,
        id=str(uuid4()),
        tenant_id="tenant-a",
        username="admin",
        kind="user",
        permissions=frozenset(
            {
                Permission.READ,
                Permission.EDIT,
                Permission.EXECUTE,
                Permission.CONNECTION_MANAGE,
            }
        ),
    )


# ---------------------------------------------------------------------------
# 1. shared/network.py: IPv6 解析、文字地址校验、双栈/多 CIDR 白名单与作用域 DNS 守卫
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("[::1]:9092", ("::1", 9092)),
        ("[2001:db8::1]:443", ("2001:db8::1", 443)),
        ("[2001:db8::1]", ("2001:db8::1", 9092)),
        ("2001:db8::1", ("2001:db8::1", 9092)),
        ("broker.example:9093", ("broker.example", 9093)),
        ("broker.example", ("broker.example", 9092)),
    ],
)
def test_parse_host_port_handles_ipv6_and_standard_hosts(raw: str, expected: tuple[str, int]) -> None:
    assert parse_host_port(raw, default_port=9092) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "[::1]:abc",
        "[::1]:0",
        "[::1]:70000",
        "[::1]extra",
        "[::1",
        "broker.example:abc",
        "broker.example:0",
        "broker.example:65536",
        ":9092",
        "[]:9092",
        "not::valid::ipv6::zzzz",
    ],
)
def test_parse_host_port_rejects_malformed_input_with_domain_error(raw: str) -> None:
    with pytest.raises(DomainError) as caught:
        parse_host_port(raw, default_port=9092)
    assert caught.value.code == "INVALID_ENDPOINT"


def test_format_helpers_and_pin_resolved_url_bracket_ipv6() -> None:
    assert format_host_port("2001:db8::1", 9093) == "[2001:db8::1]:9093"
    assert format_host_port("[2001:db8::1]", 9093) == "[2001:db8::1]:9093"
    assert format_host_header("2001:db8::1") == "[2001:db8::1]"
    assert format_host_header("2001:db8::1", 443, default_port=443) == "[2001:db8::1]"
    assert format_host_header("2001:db8::1", 8443, default_port=443) == "[2001:db8::1]:8443"
    pinned, host_header = pin_resolved_url("https://[2001:db8::1]/v1", ("2001:db8::1",))
    assert pinned == "https://[2001:db8::1]/v1"
    assert host_header == "[2001:db8::1]"


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "LOCALHOST.",
        "sub.localhost",
        "[::1]",
        "::1",
        "[::ffff:127.0.0.1]",
        "2130706433",
        "0x7f000001",
        "0177.0.0.1",
        "0x7f.0.0.1",
        "127.0x0.0.1",
        "127.1",
    ],
)
def test_validate_literal_host_blocks_obfuscated_and_loopback_hosts(host: str) -> None:
    with pytest.raises(DomainError) as caught:
        validate_literal_host(host)
    assert caught.value.code == "SSRF_BLOCKED"


@pytest.mark.parametrize(
    "host",
    ["cafe.de", "ab.cd", "feed.be", "dead.beef", "0x.example.com", "123.example.com"],
)
def test_validate_literal_host_allows_valid_domains_resembling_hex(host: str) -> None:
    validate_literal_host(host)


def test_allowlisted_supports_dual_stack_multi_cidr_and_single_pass_iterators() -> None:
    addresses = (
        ipaddress.ip_address("10.0.0.8"),
        ipaddress.ip_address("fd00::8"),
    )
    # 传入一次性生成器，确保多条 CIDR 不会因重复消费迭代器导致漏判。
    assert _allowlisted("dual.internal", (addr for addr in addresses), ("192.168.0.0/16", "10.0.0.0/8", "fd00::/8"))
    # 若双栈结果中混入未放行的元数据地址，仍必须整体拒绝。
    mixed = (
        ipaddress.ip_address("10.0.0.8"),
        ipaddress.ip_address("fd00:ec2::254"),
    )
    assert not _allowlisted("dual.internal", mixed, ("10.0.0.0/8",))


@pytest.mark.asyncio
async def test_validate_resolved_host_allows_dual_stack_across_multiple_cidrs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def getaddrinfo(*args: object, **kwargs: object):
        return [
            (2, 1, 6, "", ("10.1.2.3", 443)),
            (10, 1, 6, "", ("fd12:3456::1", 443, 0, 0)),
        ]

    monkeypatch.setattr("agent_platform.shared.network.socket.getaddrinfo", getaddrinfo)
    resolved = await validate_resolved_host(
        "dual.internal", 443, allowlist=("10.0.0.0/8", "fd12::/16")
    )
    assert resolved == ("10.1.2.3", "fd12:3456::1")


@pytest.mark.asyncio
async def test_outbound_dns_policy_is_scoped_and_never_blocks_platform_mysql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    calls: list[str] = []

    async def fake_getaddrinfo(host: str | None, port: int | str | None, *args: object, **kwargs: object):
        calls.append(str(host))
        if host == "rebind.example":
            return [(2, 1, 6, "", ("169.254.169.254", int(port or 0)))]
        if host == "127.0.0.1":
            return [(2, 1, 6, "", ("127.0.0.1", int(port or 0)))]
        if host == "internal.allow":
            return [(2, 1, 6, "", ("10.0.0.9", int(port or 0)))]
        return [(2, 1, 6, "", ("93.184.216.34", int(port or 0)))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)

    # 1. 出站上下文内拦截文字回环（甚至不触发底层 getaddrinfo）和 DNS 重绑定。
    with outbound_dns_policy(()):
        with pytest.raises(DomainError) as literal_err:
            await loop.getaddrinfo("127.0.0.1", 3306)
        assert literal_err.value.code == "SSRF_BLOCKED"
        assert calls == []

        with pytest.raises(DomainError) as rebind_err:
            await loop.getaddrinfo("rebind.example", 443)
        assert rebind_err.value.code == "SSRF_BLOCKED"

    # 2. 同一事件循环上，上下文之外的平台 MySQL 连接 127.0.0.1 必须完全畅通。
    platform_records = await loop.getaddrinfo("127.0.0.1", 3306)
    assert platform_records[0][4][0] == "127.0.0.1"

    # 3. 不同白名单可在同一事件循环切换而不触发 NETWORK_POLICY_CONFLICT。
    with outbound_dns_policy(("10.0.0.0/8",)):
        allowed_records = await loop.getaddrinfo("internal.allow", 5432)
        assert allowed_records[0][4][0] == "10.0.0.9"


@pytest.mark.asyncio
async def test_checked_getaddrinfo_rejects_bytes_none_and_empty_but_allows_ai_passive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    calls: list[tuple[object, int]] = []

    async def fake_getaddrinfo(
        host: object,
        port: int | str | None,
        *,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ):
        calls.append((host, flags))
        if host in (b"rebind.example", "rebind.example"):
            return [(2, 1, 6, "", ("169.254.169.254", int(port or 0)))]
        if host in (b"public.example", "public.example"):
            return [(2, 1, 6, "", ("93.184.216.34", int(port or 0)))]
        return [(2, 1, 6, "", ("127.0.0.1", int(port or 0)))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)

    with outbound_dns_policy(()):
        # bytes / bytearray 文字回环地址必须被拦截且不触发底层解析。
        for raw_loopback in (b"127.0.0.1", bytearray(b"127.0.0.1"), b"::1"):
            with pytest.raises(DomainError) as err:
                await loop.getaddrinfo(raw_loopback, 3306)  # type: ignore[arg-type]
            assert err.value.code == "SSRF_BLOCKED"
            assert err.value.status_code == 422
        assert calls == []

        # 无效编码 bytes、None、空字符串（未设 AI_PASSIVE）必须返回 422 INVALID_ENDPOINT。
        for invalid_host in (b"\xff\xfe", None, "", "   ", b"", b"   "):
            with pytest.raises(DomainError) as invalid_err:
                await loop.getaddrinfo(invalid_host, 3306)  # type: ignore[arg-type]
            assert invalid_err.value.code == "INVALID_ENDPOINT"
            assert invalid_err.value.status_code == 422
        assert calls == []

        # bytes 域名解析到私网地址仍必须被拦截，解析到公网地址正常放行。
        with pytest.raises(DomainError) as rebind_err:
            await loop.getaddrinfo(b"rebind.example", 443)
        assert rebind_err.value.code == "SSRF_BLOCKED"
        assert rebind_err.value.status_code == 422

        public_records = await loop.getaddrinfo(b"public.example", 443)
        assert public_records[0][4][0] == "93.184.216.34"

        # AI_PASSIVE 监听套接字仍正常透传。
        passive_records = await loop.getaddrinfo(None, 8080, flags=socket.AI_PASSIVE)
        assert passive_records[0][4][0] == "127.0.0.1"
        passive_empty = await loop.getaddrinfo("", 8080, flags=socket.AI_PASSIVE)
        assert passive_empty[0][4][0] == "127.0.0.1"


@pytest.mark.asyncio
async def test_outbound_dns_policy_concurrent_coroutines_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(
        host: object,
        port: int | str | None,
        *,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ):
        await asyncio.sleep(0.01)
        if host == "127.0.0.1":
            return [(2, 1, 6, "", ("127.0.0.1", int(port or 0)))]
        if host == "internal.allow":
            return [(2, 1, 6, "", ("10.0.0.9", int(port or 0)))]
        if host == "rebind.example":
            return [(2, 1, 6, "", ("169.254.169.254", int(port or 0)))]
        return [(2, 1, 6, "", ("93.184.216.34", int(port or 0)))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)

    async def restricted_outbound_task() -> str:
        with outbound_dns_policy(()):
            await asyncio.sleep(0.005)
            with pytest.raises(DomainError) as err1:
                await loop.getaddrinfo("127.0.0.1", 3306)
            assert err1.value.code == "SSRF_BLOCKED"
            await asyncio.sleep(0.005)
            with pytest.raises(DomainError) as err2:
                await loop.getaddrinfo("rebind.example", 443)
            assert err2.value.code == "SSRF_BLOCKED"
            records = await loop.getaddrinfo("public.example", 443)
            return str(records[0][4][0])

    async def platform_internal_task() -> list[str]:
        results: list[str] = []
        for _ in range(3):
            records = await loop.getaddrinfo("127.0.0.1", 3306)
            results.append(str(records[0][4][0]))
            await asyncio.sleep(0.005)
        return results

    async def allowlisted_outbound_task() -> str:
        with outbound_dns_policy(("10.0.0.0/8",)):
            await asyncio.sleep(0.005)
            records = await loop.getaddrinfo("internal.allow", 5432)
            return str(records[0][4][0])

    restricted_ip, platform_ips, allowlisted_ip = await asyncio.gather(
        restricted_outbound_task(),
        platform_internal_task(),
        allowlisted_outbound_task(),
    )
    assert restricted_ip == "93.184.216.34"
    assert platform_ips == ["127.0.0.1", "127.0.0.1", "127.0.0.1"]
    assert allowlisted_ip == "10.0.0.9"


# ---------------------------------------------------------------------------
# 2. 非 HTTP TLS 主机名保留与作用域 DNS 守卫（PostgreSQL / Redis / MySQL / ClickHouse）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_postgresql_tls_preserves_hostname_and_guards_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_engine: dict[str, object] = {}
    captured_connect: dict[str, object] = {}

    async def allow_host(host: str, port: int, *, allowlist=()):
        assert host == "pg.example.com" and port == 5432
        return ("93.184.216.34",)

    monkeypatch.setattr("agent_platform.adapters.pools.registry.validate_resolved_host", allow_host)

    class DummyEngine:
        async def dispose(self) -> None:
            return None

    def fake_create_engine(url, **kwargs):
        captured_engine["url"] = url
        captured_engine.update(kwargs)
        return DummyEngine()

    monkeypatch.setattr("agent_platform.adapters.pools.registry.create_async_engine", fake_create_engine)

    import asyncpg

    async def fake_asyncpg_connect(**kwargs: object):
        from agent_platform.shared.network import _ACTIVE_OUTBOUND_ALLOWLIST

        captured_connect.update(kwargs)
        captured_connect["active_allowlist"] = _ACTIVE_OUTBOUND_ALLOWLIST.get()
        return object()

    monkeypatch.setattr(asyncpg, "connect", fake_asyncpg_connect)

    snapshot = ConnectionSnapshot(
        id="pg-1",
        revision=1,
        kind="postgresql",
        config=ConnectionConfig(host="pg.example.com", port=5432, database="review", tls=True),
    )
    resource = await DefaultPoolFactory(allowed_hosts=("10.0.0.0/8",)).create(
        snapshot, Credential(generation="1", username="reader", password="secret")
    )
    try:
        assert captured_engine["url"].host == "pg.example.com"
        creator = captured_engine["async_creator"]
        assert callable(creator)
        await creator()
        assert captured_connect["host"] == "pg.example.com"
        ssl_ctx = captured_connect["ssl"]
        assert isinstance(ssl_ctx, ssl.SSLContext)
        assert ssl_ctx.check_hostname is True
        assert ssl_ctx.verify_mode == ssl.CERT_REQUIRED
        assert captured_connect["active_allowlist"] == ("10.0.0.0/8",)
    finally:
        await resource.close()


@pytest.mark.asyncio
async def test_redis_tls_preserves_hostname_and_uses_guarded_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_host(host: str, port: int, *, allowlist=()):
        assert host == "redis.example.com" and port in {6379, 6380}
        return ("93.184.216.34",)

    monkeypatch.setattr("agent_platform.adapters.pools.registry.validate_resolved_host", allow_host)
    snapshot = ConnectionSnapshot(
        id="redis-1",
        revision=1,
        kind="redis",
        config=ConnectionConfig(host="redis.example.com", port=6380, tls=True),
    )
    resource = await DefaultPoolFactory(allowed_hosts=()).create(
        snapshot, Credential(generation="1", username="u", password="p")
    )
    try:
        assert resource.redis is not None
        assert resource.redis.auto_close_connection_pool is True
        assert resource.redis.connection_pool.connection_class is _GuardedRedisSSLConnection
        conn = resource.redis.connection_pool.make_connection()
        assert conn.host == "redis.example.com"
        assert conn.ssl_context.check_hostname is True
    finally:
        await resource.close()

    plain_snapshot = ConnectionSnapshot(
        id="redis-2",
        revision=1,
        kind="redis",
        config=ConnectionConfig(host="redis.example.com", port=6379, tls=False),
    )
    plain_resource = await DefaultPoolFactory(allowed_hosts=()).create(
        plain_snapshot, Credential(generation="1")
    )
    try:
        assert plain_resource.redis is not None
        assert plain_resource.redis.connection_pool.connection_class is _GuardedRedisConnection
    finally:
        await plain_resource.close()


@pytest.mark.asyncio
async def test_clickhouse_tls_sets_bracketed_host_header_with_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_host(host: str, port: int, *, allowlist=()):
        if host == "ch.example.com":
            return ("fd12:3456::10",)
        return ("fd12:3456::20",)

    monkeypatch.setattr("agent_platform.adapters.pools.registry.validate_resolved_host", allow_host)

    # 1. 域名 + 非默认端口：Host 保留 host:port，拨号 base_url 固定为带方括号的 IPv6。
    domain_snapshot = ConnectionSnapshot(
        id="ch-1",
        revision=1,
        kind="clickhouse",
        config=ConnectionConfig(host="ch.example.com", port=8443, tls=True),
    )
    domain_resource = await DefaultPoolFactory().create(domain_snapshot, Credential(generation="1"))
    try:
        assert domain_resource.client is not None
        assert domain_resource.client.headers["Host"] == "ch.example.com:8443"
        assert str(domain_resource.client.base_url) == "https://[fd12:3456::10]:8443"
    finally:
        await domain_resource.close()

    # 2. 真实 IPv6 host + 非默认端口：Host 必须为 [host]:port，base_url 同样带方括号。
    ipv6_snapshot = ConnectionSnapshot(
        id="ch-2",
        revision=1,
        kind="clickhouse",
        config=ConnectionConfig(host="fd12:3456::20", port=8443, tls=True),
    )
    ipv6_resource = await DefaultPoolFactory(allowed_hosts=("fd12:3456::/16",)).create(
        ipv6_snapshot, Credential(generation="1")
    )
    try:
        assert ipv6_resource.client is not None
        assert ipv6_resource.client.headers["Host"] == "[fd12:3456::20]:8443"
        assert str(ipv6_resource.client.base_url) == "https://[fd12:3456::20]:8443"
    finally:
        await ipv6_resource.close()

    # 3. 真实 IPv6 host + 默认 TLS 端口 443：Host 仍保留方括号且省略默认端口。
    ipv6_default_port = ConnectionSnapshot(
        id="ch-3",
        revision=1,
        kind="clickhouse",
        config=ConnectionConfig(host="fd12:3456::20", port=443, tls=True),
    )
    ipv6_default_resource = await DefaultPoolFactory(allowed_hosts=("fd12:3456::/16",)).create(
        ipv6_default_port, Credential(generation="1")
    )
    try:
        assert ipv6_default_resource.client is not None
        assert ipv6_default_resource.client.headers["Host"] == "[fd12:3456::20]"
        assert str(ipv6_default_resource.client.base_url) == "https://[fd12:3456::20]"
    finally:
        await ipv6_default_resource.close()


@pytest.mark.asyncio
async def test_asyncmy_redis_and_kafka_dial_under_active_outbound_dns_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncmy
    from redis.asyncio.connection import Connection as RedisConnection
    from redis.asyncio.connection import SSLConnection as RedisSSLConnection

    seen_allowlists: dict[str, tuple[str, ...] | None] = {}

    # 1. asyncmy _connect_single_statement
    async def fake_asyncmy_connect(self: object) -> None:
        seen_allowlists["asyncmy"] = _ACTIVE_OUTBOUND_ALLOWLIST.get()

    monkeypatch.setattr(asyncmy.Connection, "connect", fake_asyncmy_connect)
    mysql_snapshot = ConnectionSnapshot(
        id="mysql-1",
        revision=1,
        kind="sql",
        config=ConnectionConfig(host="mysql.example.com", port=3306, database="review", tls=True),
    )
    handle = await DefaultPoolFactory._connect_single_statement(
        mysql_snapshot,
        Credential(generation="1", username="reader", password="secret"),
        allowed_hosts=("10.10.0.0/16",),
    )
    handle.close()
    assert seen_allowlists["asyncmy"] == ("10.10.0.0/16",)
    assert _ACTIVE_OUTBOUND_ALLOWLIST.get() is None

    # 2. Redis 明文与 TLS 连接 _connect
    async def fake_redis_connect(self: object) -> None:
        seen_allowlists["redis_plain"] = _ACTIVE_OUTBOUND_ALLOWLIST.get()

    async def fake_redis_ssl_connect(self: object) -> None:
        seen_allowlists["redis_ssl"] = _ACTIVE_OUTBOUND_ALLOWLIST.get()

    monkeypatch.setattr(RedisConnection, "_connect", fake_redis_connect)
    monkeypatch.setattr(RedisSSLConnection, "_connect", fake_redis_ssl_connect)
    plain_conn = _GuardedRedisConnection(
        host="redis.example.com", port=6379, allowed_hosts=("10.20.0.0/16",)
    )
    await plain_conn._connect()
    ssl_conn = _GuardedRedisSSLConnection(
        host="redis.example.com", port=6380, allowed_hosts=("10.30.0.0/16",)
    )
    await ssl_conn._connect()
    assert seen_allowlists["redis_plain"] == ("10.20.0.0/16",)
    assert seen_allowlists["redis_ssl"] == ("10.30.0.0/16",)
    assert _ACTIVE_OUTBOUND_ALLOWLIST.get() is None

    # 3. Kafka PinnedKafkaClient._get_conn
    async def allow_kafka_host(host: str, port: int, *, allowlist=()):
        return ("93.184.216.34",)

    async def fake_kafka_get_conn(self: object, node_id: object, **kwargs: object) -> object:
        seen_allowlists["kafka"] = _ACTIVE_OUTBOUND_ALLOWLIST.get()
        return SimpleNamespace(connected=lambda: True)

    monkeypatch.setattr(
        "agent_platform.adapters.kafka.pinned_client.validate_resolved_host", allow_kafka_host
    )
    monkeypatch.setattr(AIOKafkaClient, "_get_conn", fake_kafka_get_conn)
    kafka_client = AIOKafkaClient(bootstrap_servers=["broker.example.com:9093"])
    pin_kafka_client(kafka_client, ("10.40.0.0/16",))
    kafka_client.cluster._brokers[1] = BrokerMetadata(1, "broker.example.com", 9093, None)
    try:
        conn = await kafka_client._get_conn(1)
        assert conn is not None
        assert seen_allowlists["kafka"] == ("10.40.0.0/16",)
        assert _ACTIVE_OUTBOUND_ALLOWLIST.get() is None
    finally:
        await kafka_client.close()


# ---------------------------------------------------------------------------
# 3. TLS Kafka Broker 元数据 SSRF 校验（bootstrap / _metadata_update / fetch_all_metadata / IPv6）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_kafka_tls_bootstrap_and_metadata_update_validate_all_brokers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    validated: list[tuple[str, int]] = []

    async def validate_host(host: str, port: int, *, allowlist=()):
        validated.append((host, port))
        if host == "metadata-evil.internal":
            raise DomainError("SSRF_BLOCKED", "出站地址解析到受限制的网络范围", 422)
        return ("93.184.216.34",)

    monkeypatch.setattr(
        "agent_platform.adapters.kafka.pinned_client.validate_resolved_host", validate_host
    )

    client = AIOKafkaClient(
        bootstrap_servers=["broker.example.com:9093"],
        security_protocol="SSL",
        ssl_context=ssl.create_default_context(),
    )
    pin_kafka_client(client, ())
    assert isinstance(client, PinnedKafkaClient)

    # 1. _metadata_update 传入独立的 ClusterMetadata（例如 fetch_all_metadata()）也必须拦截恶意 broker。
    fresh_cluster = ClusterMetadata()

    async def fake_parent_metadata_update(self, cluster_metadata, topics):
        cluster_metadata._brokers[2] = BrokerMetadata(2, "metadata-evil.internal", 9093, None)
        return True

    monkeypatch.setattr(AIOKafkaClient, "_metadata_update", fake_parent_metadata_update)
    with pytest.raises(DomainError) as err:
        await client._metadata_update(fresh_cluster, None)
    assert err.value.code == "SSRF_BLOCKED"
    assert ("metadata-evil.internal", 9093) in validated
    assert fresh_cluster._brokers == {}

    # 2. bootstrap 返回的恶意 broker 元数据必须被拒绝、回滚并关闭客户端。
    closed = False

    async def fake_parent_bootstrap(self):
        self.cluster._brokers[3] = BrokerMetadata(3, "metadata-evil.internal", 9093, None)

    async def fake_close(self):
        nonlocal closed
        closed = True

    monkeypatch.setattr(AIOKafkaClient, "bootstrap", fake_parent_bootstrap)
    monkeypatch.setattr(PinnedKafkaClient, "close", fake_close)
    with pytest.raises(DomainError) as boot_err:
        await client.bootstrap()
    assert boot_err.value.code == "SSRF_BLOCKED"
    assert closed is True
    assert client.cluster._brokers == {}


@pytest.mark.asyncio
async def test_kafka_metadata_update_rolls_back_poisoned_brokers_and_keeps_synchronizer_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def validate_host(host: str, port: int, *, allowlist=()):
        if host == "169.254.169.254":
            raise DomainError("SSRF_BLOCKED", "出站地址解析到受限制的网络范围", 422)
        return ("93.184.216.34",)

    monkeypatch.setattr(
        "agent_platform.adapters.kafka.pinned_client.validate_resolved_host", validate_host
    )

    client = AIOKafkaClient(bootstrap_servers=["broker.example.com:9093"])
    pin_kafka_client(client, ())
    assert isinstance(client, PinnedKafkaClient)

    good_broker = BrokerMetadata(1, "broker.example.com", 9093, None)
    client.cluster._brokers = {1: good_broker}
    listener_seen: list[dict[int, BrokerMetadata]] = []
    client.cluster.add_listener(lambda md: listener_seen.append(dict(md._brokers)))

    refresh_attempt = 0

    async def fake_parent_metadata_update(self, cluster_metadata, topics):
        nonlocal refresh_attempt
        refresh_attempt += 1
        if refresh_attempt == 1:
            cluster_metadata._brokers = {
                99: BrokerMetadata(99, "169.254.169.254", 9093, None)
            }
            for listener in tuple(cluster_metadata._listeners):
                listener(cluster_metadata)
            return True
        cluster_metadata._brokers = {
            1: good_broker,
            2: BrokerMetadata(2, "broker2.example.com", 9093, None),
        }
        return True

    monkeypatch.setattr(AIOKafkaClient, "_metadata_update", fake_parent_metadata_update)
    client._sync_task = asyncio.create_task(client._md_synchronizer())
    try:
        # 第一次强制刷新收到恶意元数据：必须立即可观测报错（零挂死），且不污染 self.cluster._brokers 与监听器。
        with pytest.raises(DomainError) as err:
            await asyncio.wait_for(client.force_metadata_update(), timeout=2)
        assert err.value.code == "SSRF_BLOCKED"
        assert client.cluster._brokers == {1: good_broker}
        assert listener_seen == []
        assert not client._sync_task.done()

        # 后台 _md_synchronizer 仍存活，后续合法刷新能够正常完成并通知监听器。
        updated = await asyncio.wait_for(client.force_metadata_update(), timeout=2)
        assert updated is True
        assert sorted(client.cluster._brokers) == [1, 2]
        assert len(listener_seen) == 1
        assert sorted(listener_seen[0]) == [1, 2]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_kafka_consumer_driver_parses_ipv6_and_rejects_invalid_port() -> None:
    assert KafkaConsumerDriver._parse_address("[2001:db8::1]:9093") == ("2001:db8::1", 9093)
    with pytest.raises(DomainError) as err:
        KafkaConsumerDriver._parse_address("[::1]:abc")
    assert err.value.code == "INVALID_ENDPOINT"

    runtime = SubscriptionRuntime(
        id="sub-1",
        tenant_id="tenant-a",
        revision=1,
        topic="events",
        source_id="sub-1",
        consumer_group="group-1",
        initial_position=InitialPosition.EARLIEST,
        connection=ConnectionSnapshot(
            id="conn-1",
            revision=1,
            kind="kafka",
            config=ConnectionConfig(kafka_bootstrap_servers=["[::1]:abc"]),
        ),
        credential_generation=1,
        actor=_actor(),
        partition_offsets=MappingProxyType({}),
    )
    driver = KafkaConsumerDriver(runtime, Credential(generation="1"), ManagedKafkaSettings(_env_file=None))
    with pytest.raises(DomainError) as start_err:
        await driver.start(object())  # type: ignore[arg-type]
    assert start_err.value.code == "INVALID_ENDPOINT"


# ---------------------------------------------------------------------------
# 4. WebSocket 重复 Host 头真实线协议验证与 WSS SNI 参数验证
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_websocket_push_sink_emits_single_exact_host_header_on_wire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_upgrade = bytearray()
    upgrade_received = asyncio.Event()

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while b"\r\n\r\n" not in raw_upgrade:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                raw_upgrade.extend(chunk)
            upgrade_received.set()
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def fake_resolve(url: str, *, allowlist=()):
        assert url == f"http://hook.example:{port}/events"
        return ("127.0.0.1",)

    monkeypatch.setattr(web_sinks_module, "validate_resolved_target", fake_resolve)
    try:
        sink_request = SinkRequest(
            delivery_id="del-1",
            tenant_id="tenant-a",
            event_id="ev-1",
            payload={"event_id": "ev-1", "score": 9},
            payload_digest="digest",
            output=ResultOutput(id="ws", kind="websocket", connection_ref="target", path="/events"),
            redis_command=None,
            expires_at=None,
        )
        async with httpx.AsyncClient(
            base_url=f"http://hook.example:{port}",
            headers={"Authorization": "Bearer secret", "Host": "ignored.example"},
        ) as client:
            with pytest.raises(DomainError) as err:
                await WebSocketPushSink().send(
                    sink_request, PoolResource(client=client, allowed_hosts=())
                )
            assert err.value.code == "WEBSOCKET_HANDSHAKE_REJECTED"
        await asyncio.wait_for(upgrade_received.wait(), timeout=2)
    finally:
        server.close()
        await server.wait_closed()

    wire_lines = raw_upgrade.decode("latin1").split("\r\n")
    host_headers = [line for line in wire_lines if line.lower().startswith("host:")]
    assert host_headers == [f"Host: hook.example:{port}"]
    assert any(line.lower() == "authorization: bearer secret" for line in wire_lines)
    assert any(line.lower() == "idempotency-key: ev-1" for line in wire_lines)


@pytest.mark.asyncio
async def test_websocket_wss_preserves_original_uri_and_sni_server_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_resolve(url: str, *, allowlist=()):
        return ("203.0.113.25",)

    class FakeWSConn:
        def __init__(self, uri: str, **kwargs: object) -> None:
            captured["uri"] = uri
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def send(self, payload: str) -> None:
            captured["sent"] = payload

        async def recv(self) -> str:
            return json.dumps({"event_id": "ev-2", "status": "accepted"})

    monkeypatch.setattr(web_sinks_module, "validate_resolved_target", fake_resolve)
    monkeypatch.setattr(web_sinks_module, "FixedWebSocketConnection", FakeWSConn)

    sink_request = SinkRequest(
        delivery_id="del-2",
        tenant_id="tenant-a",
        event_id="ev-2",
        payload={"event_id": "ev-2"},
        payload_digest="digest",
        output=ResultOutput(id="ws", kind="websocket", connection_ref="target", path="/push"),
        redis_command=None,
        expires_at=None,
    )
    async with httpx.AsyncClient(base_url="https://hook.example:8443") as client:
        receipt = await WebSocketPushSink().send(
            sink_request, PoolResource(client=client, allowed_hosts=())
        )
    assert receipt == {"event_id": "ev-2", "acknowledged": True}
    assert captured["uri"] == "wss://hook.example:8443/push"
    assert captured["host"] == "203.0.113.25"
    assert captured["port"] == 8443
    assert captured["server_hostname"] == "hook.example"
    assert "host" not in {k.lower() for k in captured["additional_headers"]}  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 5. MCP SSE 同源 endpoint 与重定向防护（使用真实 mcp.client.sse.sse_client）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "malicious_endpoint",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://evil.example/messages",
        "//attacker.example/messages",
        "http://mcp.example:8443/messages",
        "https://mcp.example:9443/messages",
    ],
)
async def test_mcp_sse_rejects_cross_origin_endpoint_without_sending_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
    malicious_endpoint: str,
) -> None:
    from mcp.client.sse import sse_client

    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=f"event: endpoint\ndata: {malicious_endpoint}\n\n".encode(),
                request=request,
            )
        return httpx.Response(200, request=request)

    origin = _url_origin(httpx.URL("https://mcp.example:8443/sse"))

    def client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"Authorization": "Bearer top-secret", **(headers or {})},
            timeout=timeout,
            auth=auth,
            transport=_PinnedHTTPTransport(
                "mcp.example",
                ("203.0.113.18",),
                httpx.MockTransport(handler),
                expected_origin=origin,
            ),
            trust_env=False,
            follow_redirects=False,
        )

    with pytest.raises((Exception, BaseException)) as exc_info:
        async with sse_client(
            "https://mcp.example:8443/sse",
            headers={"Authorization": "Bearer top-secret"},
            httpx_client_factory=client_factory,
        ):
            pass
    unwrapped = MCPRemoteClient._domain_error(exc_info.value)
    assert unwrapped is not None and unwrapped.code == "SSRF_BLOCKED"

    # 只允许发出了初始 SSE GET，绝不能向跨源地址发出任何 POST 或泄露 Authorization。
    assert len(seen_requests) == 1
    assert seen_requests[0].method == "GET"
    assert seen_requests[0].url.host == "203.0.113.18"


@pytest.mark.asyncio
async def test_mcp_sse_rejects_crlf_split_across_chunks_without_hanging() -> None:
    from mcp.client.sse import sse_client

    seen_requests: list[httpx.Request] = []

    class SplitCRLFSSE(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"event: endpoint\r"
            yield b"\ndata: https://evil.example/messages\r\n\r\n"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=SplitCRLFSSE(),
                request=request,
            )
        return httpx.Response(200, request=request)

    origin = _url_origin(httpx.URL("https://mcp.example:8443/sse"))

    def client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"Authorization": "Bearer top-secret", **(headers or {})},
            timeout=timeout,
            auth=auth,
            transport=_PinnedHTTPTransport(
                "mcp.example",
                ("203.0.113.18",),
                httpx.MockTransport(handler),
                expected_origin=origin,
            ),
            trust_env=False,
            follow_redirects=False,
        )

    async def run_client() -> None:
        async with sse_client(
            "https://mcp.example:8443/sse",
            headers={"Authorization": "Bearer top-secret"},
            httpx_client_factory=client_factory,
        ):
            pass

    with pytest.raises((Exception, BaseException)) as exc_info:
        await asyncio.wait_for(run_client(), timeout=2)
    unwrapped = MCPRemoteClient._domain_error(exc_info.value)
    assert unwrapped is not None and unwrapped.code == "SSRF_BLOCKED"
    assert unwrapped.status_code == 422
    assert len(seen_requests) == 1
    assert seen_requests[0].method == "GET"


@pytest.mark.asyncio
async def test_mcp_sse_stream_bounds_large_events_and_preserves_split_multibyte_utf8() -> None:
    origin = _url_origin(httpx.URL("https://mcp.example:8443/sse"))
    base_url = "https://mcp.example:8443/sse"

    class ChunkStream(httpx.AsyncByteStream):
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks

        async def __aiter__(self):
            for chunk in self._chunks:
                yield chunk

    # 1. 超大单行（> 64 KiB）与多行（> 64 KiB）合法 event: message 必须正常透传，不被误杀。
    single_big_payload = "x" * (70 * 1024)
    multi_line_chunks = [
        b"event: message\r\n",
        f"data: {single_big_payload}\r\n\r\n".encode(),
        b"event: message\n",
        *[f"data: {'y' * 2048}\n".encode() for _ in range(40)],
        b"\n",
    ]
    guard_ok = _SSEOriginGuardStream(
        ChunkStream(multi_line_chunks),
        base_url=base_url,
        expected_origin=origin,
    )
    collected = b"".join([chunk async for chunk in guard_ok])
    assert collected == b"".join(multi_line_chunks)

    # 2. 超大单行 event: endpoint（> 16 KiB）必须立即被 422 SSRF_BLOCKED 拒绝。
    oversized_single_endpoint = [
        b"event: endpoint\n",
        f"data: /messages?pad={'a' * (17 * 1024)}\n\n".encode(),
    ]
    guard_big_single = _SSEOriginGuardStream(
        ChunkStream(oversized_single_endpoint),
        base_url=base_url,
        expected_origin=origin,
    )
    with pytest.raises(Exception) as single_err:
        _ = [chunk async for chunk in guard_big_single]
    unwrapped_single = MCPRemoteClient._domain_error(single_err.value)
    assert unwrapped_single is not None
    assert unwrapped_single.code == "SSRF_BLOCKED"
    assert unwrapped_single.status_code == 422

    # 3. 多行累计超限（> 16 KiB）且 data: 在 event: endpoint 之前也必须拒绝。
    oversized_multi_endpoint = [
        *[f"data: {'b' * 4096}\n".encode() for _ in range(5)],
        b"event: endpoint\n\n",
    ]
    guard_big_multi = _SSEOriginGuardStream(
        ChunkStream(oversized_multi_endpoint),
        base_url=base_url,
        expected_origin=origin,
    )
    with pytest.raises(Exception) as multi_err:
        _ = [chunk async for chunk in guard_big_multi]
    unwrapped_multi = MCPRemoteClient._domain_error(multi_err.value)
    assert unwrapped_multi is not None
    assert unwrapped_multi.code == "SSRF_BLOCKED"
    assert unwrapped_multi.status_code == 422

    # 4. 多字节 UTF-8 跨片拆分：同源中文路径正常透传，跨源中文路径准确拒绝且不乱码。
    same_origin_utf8 = "event: endpoint\r\ndata: /路径/消息\r\n\r\n".encode()
    split_at = same_origin_utf8.index("路".encode()) + 1
    guard_utf8_ok = _SSEOriginGuardStream(
        ChunkStream([same_origin_utf8[:split_at], same_origin_utf8[split_at:]]),
        base_url=base_url,
        expected_origin=origin,
    )
    assert b"".join([chunk async for chunk in guard_utf8_ok]) == same_origin_utf8

    evil_utf8 = "event: endpoint\r\ndata: https://evil.example/路径\r\n\r\n".encode()
    evil_split = evil_utf8.index("路".encode()) + 2
    guard_utf8_evil = _SSEOriginGuardStream(
        ChunkStream([evil_utf8[:evil_split], evil_utf8[evil_split:]]),
        base_url=base_url,
        expected_origin=origin,
    )
    with pytest.raises(Exception) as utf8_err:
        _ = [chunk async for chunk in guard_utf8_evil]
    unwrapped_utf8 = MCPRemoteClient._domain_error(utf8_err.value)
    assert unwrapped_utf8 is not None and unwrapped_utf8.code == "SSRF_BLOCKED"


@pytest.mark.asyncio
async def test_mcp_query_session_returns_422_for_cross_origin_sse_and_invalid_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolve(url: str, *, allowlist=()):
        return ("203.0.113.18",)

    monkeypatch.setattr(mcp_module, "validate_resolved_target", resolve)

    # 1. query_session 遇到跨源 SSE endpoint 必须返回 422 SSRF_BLOCKED（而非 502 MCP_CONNECTION_FAILED）。
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=b"event: endpoint\r\ndata: https://evil.example/messages\r\n\r\n",
            request=request,
        )

    orig_transport_init = _PinnedHTTPTransport.__init__

    def patched_transport_init(
        self: _PinnedHTTPTransport,
        server_hostname: str,
        addresses: tuple[str, ...] = (),
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        expected_origin: tuple[str, str, int] | None = None,
    ) -> None:
        orig_transport_init(
            self,
            server_hostname,
            addresses,
            httpx.MockTransport(handler),
            expected_origin=expected_origin,
        )

    monkeypatch.setattr(_PinnedHTTPTransport, "__init__", patched_transport_init)
    remote = MCPRemoteClient(
        {
            "url": "https://mcp.example:8443/sse",
            "transport": "sse",
            "allowed_tools": [],
        },
        {"bearer_token": "secret"},
    )
    with pytest.raises(DomainError) as sse_err:
        async with remote.query_session():
            pass
    assert sse_err.value.code == "SSRF_BLOCKED"
    assert sse_err.value.status_code == 422

    # 2. 非法 URL / 端口在 session() 中统一返回 422 INVALID_ENDPOINT（而非 502）。
    for bad_url in ("https://mcp.example:abc/sse", "https://mcp.example:99999/sse"):
        bad_remote = MCPRemoteClient(
            {"url": bad_url, "transport": "sse", "allowed_tools": []},
            {},
        )
        with pytest.raises(DomainError) as url_err:
            async with bad_remote.query_session():
                pass
        assert url_err.value.code == "INVALID_ENDPOINT"
        assert url_err.value.status_code == 422
        with pytest.raises(DomainError) as list_err:
            await bad_remote.list_tools()
        assert list_err.value.code == "INVALID_ENDPOINT"
        assert list_err.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "same_origin_endpoint",
    [
        "/messages?session_id=42",
        "https://mcp.example:8443/messages?session_id=42",
    ],
)
async def test_mcp_sse_allows_same_origin_endpoint_and_pins_post_with_sni(
    same_origin_endpoint: str,
) -> None:
    from mcp.client.sse import sse_client
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCMessage

    seen_requests: list[httpx.Request] = []
    post_received = asyncio.Event()

    class KeepOpenSSE(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield f"event: endpoint\ndata: {same_origin_endpoint}\n\n".encode()
            await post_received.wait()

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=KeepOpenSSE(),
                request=request,
            )
        post_received.set()
        return httpx.Response(202, request=request)

    origin = _url_origin(httpx.URL("https://mcp.example:8443/sse"))

    def client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"Authorization": "Bearer valid-tok", **(headers or {})},
            timeout=timeout,
            auth=auth,
            transport=_PinnedHTTPTransport(
                "mcp.example",
                ("203.0.113.18",),
                httpx.MockTransport(handler),
                expected_origin=origin,
            ),
            trust_env=False,
            follow_redirects=False,
        )

    async with sse_client(
        "https://mcp.example:8443/sse",
        headers={"Authorization": "Bearer valid-tok"},
        httpx_client_factory=client_factory,
    ) as (_read_stream, write_stream):
        await write_stream.send(
            SessionMessage(
                JSONRPCMessage.model_validate({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            )
        )
        await asyncio.wait_for(post_received.wait(), timeout=2)

    post_requests = [req for req in seen_requests if req.method == "POST"]
    assert len(post_requests) == 1
    assert post_requests[0].url.host == "203.0.113.18"
    assert post_requests[0].url.port == 8443
    assert post_requests[0].url.path == "/messages"
    assert post_requests[0].headers["host"] == "mcp.example:8443"
    assert post_requests[0].extensions["sni_hostname"] == "mcp.example"
    assert post_requests[0].headers["authorization"] == "Bearer valid-tok"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "https://attacker.example/messages",
        "http://mcp.example:8443/messages",
        "https://mcp.example:9443/messages",
        "https://user:pass@mcp.example:8443/messages",
    ],
)
async def test_mcp_pinned_transport_rejects_cross_origin_and_userinfo_before_send(
    bad_url: str,
) -> None:
    sent: list[httpx.Request] = []
    transport = _PinnedHTTPTransport(
        "mcp.example",
        ("203.0.113.18",),
        httpx.MockTransport(lambda req: (sent.append(req), httpx.Response(200, request=req))[1]),
        expected_origin=_url_origin(httpx.URL("https://mcp.example:8443/sse")),
    )
    try:
        with pytest.raises(DomainError) as err:
            await transport.handle_async_request(
                httpx.Request("POST", bad_url, headers={"Authorization": "Bearer secret"})
            )
        assert err.value.code == "SSRF_BLOCKED"
        assert sent == []
    finally:
        await transport.aclose()


@pytest.mark.asyncio
async def test_mcp_pinned_transport_blocks_redirects_including_same_origin_and_https_upgrade() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            307,
            headers={"Location": "https://mcp.example/other"},
            request=request,
        )

    transport = _PinnedHTTPTransport(
        "mcp.example",
        ("203.0.113.18",),
        httpx.MockTransport(handler),
        expected_origin=_url_origin(httpx.URL("http://mcp.example/sse")),
    )
    try:
        with pytest.raises(DomainError) as err:
            await transport.handle_async_request(httpx.Request("GET", "http://mcp.example/sse"))
        assert err.value.code == "SSRF_BLOCKED"
        assert len(sent) == 1
    finally:
        await transport.aclose()


@pytest.mark.asyncio
async def test_mcp_streamable_http_passes_logical_origin_to_sdk_and_pins_in_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    async def resolve(url: str, *, allowlist=()):
        return ("203.0.113.18",)

    class FakeStreamable:
        def __init__(self, url: str, http_client: httpx.AsyncClient) -> None:
            seen["url"] = url
            seen["transport"] = http_client._transport

        async def __aenter__(self):
            return object(), object(), lambda: None

        async def __aexit__(self, *args: object) -> None:
            return None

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
    monkeypatch.setattr(mcp_module, "streamable_http_client", FakeStreamable)
    monkeypatch.setattr(mcp_module, "ClientSession", FakeSession)
    remote = MCPRemoteClient(
        {"url": "https://mcp.example:8443/mcp", "transport": "streamable_http", "allowed_tools": []},
        {"bearer_token": "tok"},
    )
    async with remote.session():
        pass
    assert seen["url"] == "https://mcp.example:8443/mcp"
    transport = seen["transport"]
    assert isinstance(transport, _PinnedHTTPTransport)
    assert transport.expected_origin == ("https", "mcp.example", 8443)


# ---------------------------------------------------------------------------
# 6. 凭据端点绑定（ConnectionService.revise / DeliveryDestinationService / DirectKafkaTopicService）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_connection_revise_rejects_endpoint_change_without_new_credential_and_never_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    actor = _actor()
    probed = False
    decrypted = False

    async def fail_if_probed(*args: object, **kwargs: object):
        nonlocal probed
        probed = True
        raise AssertionError("不得携带旧凭据探测新端点")

    monkeypatch.setattr("agent_platform.modules.connections.service.probe_connection", fail_if_probed)

    row = SimpleNamespace(
        id=10,
        uid=str(uuid4()),
        tenant_id=actor.tenant_id,
        kind="http",
        active_revision=1,
        credential_generation=1,
        credential_ciphertext="encrypted-secret",
        credential_revisions=[1],
        enabled=False,  # 同时验证停用连接也可读取当前修订并正确校验
        deleted_at=None,
    )
    rev = SimpleNamespace(config={"base_url": "https://old.example", "tls": True})

    session = SimpleNamespace(
        scalar=AsyncMock(return_value=rev),
        add=lambda _x: None,
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    service = ConnectionService(session, settings)  # type: ignore[arg-type]
    monkeypatch.setattr(service, "get", AsyncMock(return_value=row))
    monkeypatch.setattr(service, "_assert_independent_connection", AsyncMock())

    def fail_if_decrypted(_row: object):
        nonlocal decrypted
        decrypted = True
        raise AssertionError("修改端点缺失新凭据时不得解密旧凭据")

    monkeypatch.setattr(service, "_decrypt", fail_if_decrypted)

    with pytest.raises(DomainError) as err:
        await service.revise(
            row.uid,
            ReviseConnectionCommand(
                expected_revision=1,
                config=ConnectionConfig(base_url="https://attacker.example", tls=True),
                credential=None,
            ),
            actor,
        )
    assert err.value.code == "CREDENTIAL_REQUIRED"
    assert probed is False
    assert decrypted is False


@pytest.mark.asyncio
async def test_connection_revise_allows_non_endpoint_change_on_disabled_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    actor = _actor()
    row = SimpleNamespace(
        id=10,
        uid=str(uuid4()),
        tenant_id=actor.tenant_id,
        kind="sql",
        active_revision=1,
        credential_generation=1,
        credential_ciphertext="encrypted-secret",
        credential_revisions=None,
        enabled=False,
        deleted_at=None,
    )
    rev = SimpleNamespace(
        config={"host": "db.example", "port": 3306, "database": "review", "tls": True, "read_timeout_seconds": 10}
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=rev),
        add=lambda _x: None,
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    service = ConnectionService(session, settings)  # type: ignore[arg-type]
    monkeypatch.setattr(service, "get", AsyncMock(return_value=row))
    monkeypatch.setattr(service, "_assert_independent_connection", AsyncMock())
    monkeypatch.setattr(service, "describe", AsyncMock(return_value={"revision": 2}))

    result = await service.revise(
        row.uid,
        ReviseConnectionCommand(
            expected_revision=1,
            config=ConnectionConfig(
                host="db.example", port=3306, database="review", tls=True, read_timeout_seconds=30
            ),
            credential=None,
        ),
        actor,
    )
    assert result == {"revision": 2}
    assert row.active_revision == 2
    assert row.credential_ciphertext == "encrypted-secret"


@pytest.mark.asyncio
async def test_delivery_destination_configuration_binds_credentials_to_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    actor = _actor()
    service = DeliveryDestinationService(SimpleNamespace(), settings)  # type: ignore[arg-type]
    old_conn = SimpleNamespace(id=5, uid=str(uuid4()), credential_ciphertext="enc")
    previous_http = SimpleNamespace(
        connection_id=5,
        config={"kind": "http", "url": "https://hook.example/a", "auth_mode": "bearer"},
    )
    row = SimpleNamespace(id=1, uid=str(uuid4()), active_version=2)
    session = SimpleNamespace(
        get=AsyncMock(return_value=old_conn),
        add=lambda _x: None,
        flush=AsyncMock(),
    )
    saved_credential = CredentialInput(headers={"Authorization": "Bearer old-token"})
    monkeypatch.setattr(ConnectionService, "snapshot", AsyncMock(return_value=object()))
    monkeypatch.setattr(
        ConnectionService, "resolve_credentials", AsyncMock(return_value=(saved_credential, 1))
    )

    # 1. HTTP URL 变更且未提交新认证 -> 拒绝沿用旧凭据。
    with pytest.raises(DomainError) as err:
        await service._configuration(
            session,  # type: ignore[arg-type]
            row,  # type: ignore[arg-type]
            DestinationConfiguration(kind="http", url="https://evil.example/a", auth=None),
            actor,
            previous_http,  # type: ignore[arg-type]
            str(uuid4()),
        )
    assert err.value.code == "DESTINATION_AUTH_REQUIRED"

    # 2. 仅变更超时等非端点字段且 auth=None -> 正常保留旧凭据。
    created_commands: list[object] = []

    async def fake_create_in_tx(self, command, _actor, **kwargs):
        created_commands.append(command)
        return str(uuid4())

    monkeypatch.setattr(ConnectionService, "create_in_transaction", fake_create_in_tx)
    monkeypatch.setattr(ConnectionService, "get", AsyncMock(return_value=SimpleNamespace(id=6)))

    await service._configuration(
        session,  # type: ignore[arg-type]
        row,  # type: ignore[arg-type]
        DestinationConfiguration(
            kind="http", url="https://hook.example/a", auth=None, timeout_seconds=30
        ),
        actor,
        previous_http,  # type: ignore[arg-type]
        str(uuid4()),
    )
    assert created_commands[-1].credential == saved_credential  # type: ignore[attr-defined]

    # 3. Kafka 仅重排相同 bootstrap 列表且未传 credential -> 正常保留旧 SASL 凭据；
    #    但更换 broker 地址 -> 拒绝沿用。
    previous_kafka = SimpleNamespace(
        connection_id=5,
        config={
            "kind": "kafka",
            "topic": "review-out",
            "kafka": {
                "bootstrap_servers": ["b1.example:9093", "b2.example:9093"],
                "security_protocol": "SASL_SSL",
                "sasl_mechanism": "PLAIN",
            },
        },
    )
    sasl_cred = CredentialInput(username="producer", password="secret")
    monkeypatch.setattr(
        ConnectionService, "resolve_credentials", AsyncMock(return_value=(sasl_cred, 1))
    )
    await service._configuration(
        session,  # type: ignore[arg-type]
        row,  # type: ignore[arg-type]
        DestinationConfiguration(
            kind="kafka",
            topic="review-out-2",
            kafka=KafkaConnectionInput(
                bootstrap_servers=["b2.example:9093", "b1.example:9093"],
                security_protocol="SASL_SSL",
                sasl_mechanism="PLAIN",
            ),
        ),
        actor,
        previous_kafka,  # type: ignore[arg-type]
        str(uuid4()),
    )
    assert created_commands[-1].credential == sasl_cred  # type: ignore[attr-defined]

    with pytest.raises(DomainError) as kafka_err:
        await service._configuration(
            session,  # type: ignore[arg-type]
            row,  # type: ignore[arg-type]
            DestinationConfiguration(
                kind="kafka",
                topic="review-out",
                kafka=KafkaConnectionInput(
                    bootstrap_servers=["evil.example:9093"],
                    security_protocol="SASL_SSL",
                    sasl_mechanism="PLAIN",
                ),
            ),
            actor,
            previous_kafka,  # type: ignore[arg-type]
            str(uuid4()),
        )
    assert kafka_err.value.code == "DESTINATION_AUTH_REQUIRED"

    # 4. 显式切到 mode="none" 变更 URL -> 清除旧凭据不沿用。
    monkeypatch.setattr(
        ConnectionService, "resolve_credentials", AsyncMock(return_value=(saved_credential, 1))
    )
    await service._configuration(
        session,  # type: ignore[arg-type]
        row,  # type: ignore[arg-type]
        DestinationConfiguration(
            kind="http",
            url="https://public.example/a",
            auth=DestinationAuth(mode="none"),
        ),
        actor,
        previous_http,  # type: ignore[arg-type]
        str(uuid4()),
    )
    assert created_commands[-1].credential is None  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_direct_kafka_topic_update_rejects_endpoint_or_protocol_change_without_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings()
    actor = _actor()
    sub_uid = str(uuid4())
    route_uid = str(uuid4())
    conn_uid = str(uuid4())
    policy_uid = str(uuid4())

    sub_row = SimpleNamespace(
        id=1,
        uid=sub_uid,
        revision=1,
        topic="events",
        consumer_group="cg-1",
        connection_id=2,
        connection_revision=1,
        partition_offsets={},
    )
    conn_row = SimpleNamespace(id=2, uid=conn_uid, credential_ciphertext="enc")
    old_snapshot = ConnectionSnapshot(
        id=conn_uid,
        revision=1,
        kind="kafka",
        config=ConnectionConfig(
            kafka_bootstrap_servers=["b1.example:9093"],
            kafka_security_protocol="SASL_SSL",
            kafka_sasl_mechanism="PLAIN",
        ),
    )

    class FakeSession:
        def __init__(self) -> None:
            self._calls = iter((0, False))

        async def scalar(self, _stmt: object):
            return next(self._calls)

    class BeginCtx:
        async def __aenter__(self):
            return FakeSession()

        async def __aexit__(self, *args: object):
            return False

    database = SimpleNamespace(sessions=SimpleNamespace(begin=lambda: BeginCtx()))
    service = DirectKafkaTopicService(database, settings)  # type: ignore[arg-type]
    monkeypatch.setattr(
        service.triggers, "get", AsyncMock(return_value=SimpleNamespace(subscription_id=sub_uid))
    )
    monkeypatch.setattr(
        "agent_platform.modules.kafka_triggers.direct_service.lock_subscription",
        AsyncMock(return_value=(sub_row, conn_row)),
    )
    monkeypatch.setattr(ConnectionService, "snapshot", AsyncMock(return_value=old_snapshot))

    for new_servers, new_proto in [
        (["evil.example:9093"], "SASL_SSL"),
        (["b1.example:9093"], "SASL_PLAINTEXT"),
    ]:
        with pytest.raises(DomainError) as err:
            await service.update(
                route_uid,
                UpdateDirectTopicCommand(
                    operation_id=uuid4(),
                    expected_subscription_revision=1,
                    expected_route_revision=1,
                    topic="events",
                    consumer_group="cg-1",
                    connection=KafkaConnectionInput(
                        bootstrap_servers=new_servers,
                        security_protocol=new_proto,  # type: ignore[arg-type]
                        sasl_mechanism="PLAIN",
                        credential=None,
                    ),
                    route=PreviewMessageRoute(
                        name="route-1",
                        policy_id=policy_uid,
                        routing_rule={
                            "mode": "ALL",
                            "conditions": [{"pointer": "/event_type", "operator": "EQ", "value": "pay"}],
                        },
                    ),
                ),
                actor,
            )
        assert err.value.code == "KAFKA_CREDENTIAL_REQUIRED"


# ---------------------------------------------------------------------------
# 7. 其他 R8 防线：SQL Server ODBC 控制字符防御 & WebSocket 过期租约冻结 UNKNOWN
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sqlserver_pool_factory_rejects_control_chars_even_on_direct_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def allow_host(host: str, port: int, *, allowlist=()):
        return ("203.0.113.10",)

    monkeypatch.setattr("agent_platform.adapters.pools.registry.validate_resolved_host", allow_host)
    snapshot = ConnectionSnapshot(
        id="mssql-1",
        revision=1,
        kind="sqlserver",
        config=ConnectionConfig(host="mssql.example.com", port=1433, tls=True),
    )
    with pytest.raises(DomainError) as err:
        await DefaultPoolFactory().create(
            snapshot, Credential(generation="1", username="sa", password="bad\x00secret")
        )
    assert err.value.code == "INVALID_CREDENTIAL"


@pytest.mark.asyncio
async def test_expired_websocket_lease_freezes_to_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime, timedelta

    from agent_platform.modules.deliveries import service as delivery_module

    now = datetime.now(UTC).replace(microsecond=0)
    row = SimpleNamespace(
        id=2,
        status=DeliveryStatus.SENDING,
        kind="websocket",
        lease_until=now - timedelta(seconds=1),
        attempt=1,
        target={"output": {"kind": "websocket"}},
        expires_at=None,
        deadline=now + timedelta(minutes=1),
        max_attempts=3,
        error_code=None,
        next_attempt_at=now,
        token="lease-token",
    )
    attempt = SimpleNamespace(status=DeliveryStatus.SENDING, error_code=None, ended_at=None)

    class Session:
        def __init__(self) -> None:
            self.values = iter((row, attempt))

        async def scalar(self, _stmt: object):
            return next(self.values)

    class Ctx:
        async def __aenter__(self):
            return Session()

        async def __aexit__(self, *args: object):
            return False

    service = DeliveryService(SimpleNamespace(sessions=SimpleNamespace(begin=lambda: Ctx())))  # type: ignore[arg-type]
    monkeypatch.setattr(delivery_module, "database_now", AsyncMock(return_value=now))
    assert await service.claim() is None
    assert row.status == DeliveryStatus.UNKNOWN
    assert row.error_code == "DELIVERY_LEASE_EXPIRED"
    assert row.next_attempt_at == DeliveryDefaults.NEVER_AUTO_RETRY
