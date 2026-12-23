"""进程/事件循环内的有界连接池注册表，按租户、版本、凭据代际和用途隔离。"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import socket
import ssl
import time
import uuid
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

import asyncmy
import httpx
from aiokafka import AIOKafkaProducer
from asyncmy.constants import CLIENT
from redis.asyncio import ConnectionPool as RedisConnectionPool
from redis.asyncio import Redis
from redis.asyncio.connection import Connection as RedisConnection
from redis.asyncio.connection import SSLConnection as RedisSSLConnection
from sqlalchemy import URL, event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import QueuePool

from agent_platform.adapters.kafka.pinned_client import pin_kafka_client
from agent_platform.adapters.pools.doris_version import DorisVersionProtocol, validate_doris_version
from agent_platform.adapters.pools.metrics import PoolMetricsSnapshot, PoolOptions, ProcessIdentity
from agent_platform.adapters.pools.source_gate import SourceGate
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.network import (
    PinnedHTTPTransport,
    ensure_scoped_dns_guard,
    format_host_header,
    format_host_port,
    outbound_dns_policy,
    parse_host_port,
    resolve_trusted_ca_file,
    validate_literal_host,
    validate_resolved_host,
    validate_url_syntax,
)
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    SourceKind,
    SourceLabels,
    Workload,
)
from agent_platform.shared.observability.registry import NullMetrics


@dataclass(frozen=True, kw_only=True)
class Credential:
    """服务端解析的凭据；generation 变更产生新池，日志/表示不输出秘密。"""

    generation: str
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)


class LeaseAuthorization(Protocol):
    """来源与池等待全部结束后复验可信执行身份；失败不得交付可发送资源。"""

    async def check(self, context: ExecutionContext, connection: ConnectionSnapshot) -> None:
        """不变更接受快照，不在钩子中发送外部请求。"""
        ...


class CredentialResolver(Protocol):
    """解析必须校验 tenant_id 对 secret_ref 的访问权限。"""

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        """返回当前有效代际；撤销或无法读取时抛错，禁止退回历史凭据。"""
        ...


@dataclass
class PoolResource:
    """池资源适配器；连接器只借用资源，不负责创建和关闭。"""

    engine: AsyncEngine | None = None
    client: httpx.AsyncClient | None = None
    credential_generation: str | None = None
    redis: Redis | None = None
    producer: AIOKafkaProducer | None = None
    websocket_ssl_context: ssl.SSLContext | None = field(default=None, repr=False)
    # None denotes a test-injected resource. Real HTTP resources always carry
    # the deployment policy so sinks can revalidate DNS immediately before use.
    allowed_hosts: tuple[str, ...] | None = field(default=None, repr=False)

    http_transport: PinnedHTTPTransport | None = field(default=None, repr=False)

    async def close(self) -> None:
        """仅在无租约或 shutdown 已排空后关闭。"""
        if self.redis is not None:
            await self.redis.aclose(close_connection_pool=True)
        if self.producer is not None:
            await self.producer.stop()
        if self.engine is not None:
            await self.engine.dispose()
        if self.client is not None:
            await self.client.aclose()


class _GuardedRedisConnection(RedisConnection):
    """在 Redis 明文连接与重连拨号期间启用上下文作用域的 DNS 出站校验。"""

    def __init__(
        self,
        *args: Any,
        allowed_hosts: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> None:
        self._allowed_hosts = tuple(allowed_hosts)
        super().__init__(*args, **kwargs)

    async def _connect(self) -> None:
        with outbound_dns_policy(self._allowed_hosts):
            await super()._connect()


class _GuardedRedisSSLConnection(RedisSSLConnection):
    """在 Redis TLS 拨号期间保留原始域名 SNI/证书校验并执行出站 DNS 校验。"""

    def __init__(
        self,
        *args: Any,
        tls_context: ssl.SSLContext | None = None,
        allowed_hosts: tuple[str, ...] = (),
        **kwargs: Any,
    ) -> None:
        self._allowed_hosts = tuple(allowed_hosts)
        super().__init__(*args, **kwargs)
        if tls_context is not None:
            # 锁版 redis-py 在首次拨号时调用同步 get()，提前填充其上下文缓存。
            self.ssl_context.context = tls_context

    async def _connect(self) -> None:
        with outbound_dns_policy(self._allowed_hosts):
            await super()._connect()


class PoolFactory(Protocol):
    """隔离驱动装配，也使生命周期可在测试中注入可观测资源。"""

    async def create(
        self, connection: ConnectionSnapshot, credential: Credential
    ) -> PoolResource: ...


def _attach_sqlserver_query_timeout(engine: AsyncEngine, timeout_seconds: float) -> None:
    """Set pyodbc's statement timeout on every aioodbc connection.

    ``connect_args['timeout']`` is the ODBC login timeout only.  The async
    adapter wraps the pyodbc connection twice, so unwrap the known layers and
    set the driver-level query timeout at connect time.  Test doubles without
    a ``sync_engine`` are intentionally left untouched.
    """

    sync_engine = getattr(engine, "sync_engine", None)
    if sync_engine is None:
        return
    timeout = max(1, math.ceil(timeout_seconds))

    @event.listens_for(sync_engine, "connect")
    def set_query_timeout(dbapi_connection: object, _connection_record: object) -> None:
        current = dbapi_connection
        for attribute in ("_connection", "_conn", "connection", "driver_connection"):
            nested = getattr(current, attribute, None)
            if nested is not None:
                current = nested
        try:
            cast(Any, current).timeout = timeout
        except (AttributeError, TypeError):
            # The driver may expose timeout as read-only.  Such a driver is
            # rejected by the connection smoke test rather than weakening the
            # outer execution deadline.
            return


class DefaultPoolFactory:
    """创建真实 SQLAlchemy asyncmy/asyncpg/aioodbc 或 httpx 池，不跨进程预创建连接。"""

    def __init__(
        self, trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
    ) -> None:
        self.trusted_ca_dir = trusted_ca_dir
        self.allowed_hosts = tuple(allowed_hosts)

    async def create(
        self,
        connection: ConnectionSnapshot,
        credential: Credential,
        *,
        cleanup_deadline: float | None = None,
    ) -> PoolResource:
        """配置TLS与池预算；探测可传单调时钟清理deadline约束部分创建失败。

        未指定deadline的原业务调用维持既有行为。探测中Kafka启动取消后，
        stop仅作预算内清理；关闭超时不替换原启动失败或取消，也不宣称源端已停止。
        """
        config = connection.config
        if connection.kind == "sqlserver" and (
            not credential.username or not credential.password
        ):
            raise DomainError(
                "SQLSERVER_CREDENTIAL_REQUIRED",
                "SQL Server 连接需要用户名和密码",
                422,
            )
        endpoint_host = config.host
        if connection.kind == "http" and config.base_url:
            from urllib.parse import urlsplit
            endpoint_host = urlsplit(config.base_url).hostname
        if endpoint_host:
            validate_literal_host(endpoint_host, self.allowed_hosts)
        # CA 路径来自持久化连接配置，任何实际创建客户端的协议都必须经过
        # realpath 和部署受控目录校验，不能把任意文件交给 TLS 库读取。
        ca_file = await asyncio.to_thread(
            resolve_trusted_ca_file, config.ca_file, self.trusted_ca_dir
        ) if config.ca_file else None
        https = connection.kind == "http" and (config.base_url or "").startswith("https:")
        use_tls = (
            "SSL" in config.kafka_security_protocol if connection.kind == "kafka"
            else connection.kind != "sqlserver" and (config.tls or https)
        )
        # 上下文仅随本租户、修订、凭据代际的池存活。新建物理连接不再同步读取证书。
        tls_context = (
            await asyncio.to_thread(ssl.create_default_context, cafile=ca_file)
            if use_tls else None
        )
        resolved_host = config.host
        resolved_bootstrap: list[str] = []
        http_pins: dict[str, tuple[str, ...]] = {}
        if connection.kind == "http" and config.base_url:
            validate_url_syntax(config.base_url)
        elif connection.kind == "kafka":
            # 保留 broker 原始域名用于 TLS SNI 与证书主机名校验；
            # 拨号与元数据刷新通过 PinnedKafkaClient + outbound_dns_policy
            # 对实际解析地址执行出站 SSRF 校验，不干扰平台内部连接。
            ensure_scoped_dns_guard()
            for address in config.kafka_bootstrap_servers:
                host, port = parse_host_port(address, default_port=9092)
                await validate_resolved_host(host, port, allowlist=self.allowed_hosts)
                resolved_bootstrap.append(format_host_port(host, port))
        elif config.host:
            addresses = await validate_resolved_host(config.host, config.port, allowlist=self.allowed_hosts)
            if connection.kind in {"sqlserver", "clickhouse"}:
                # SQL Server 通过 Server={ip,port} 固定拨号地址并以 HostNameInCertificate
                # 保留证书主机名；ClickHouse 通过 HTTP + PinnedHTTPTransport 固定目标 IP。
                # 其他驱动保留原始域名以确保 TLS SNI 与 check_hostname 完整生效。
                resolved_host = addresses[0]
                if connection.kind == "clickhouse":
                    http_pins[config.host.lower().rstrip(".")] = addresses
            else:
                ensure_scoped_dns_guard()
                resolved_host = config.host
        pinned_connection = connection
        if resolved_host and config.host and resolved_host != config.host:
            pinned_connection = connection.model_copy(
                update={"config": config.model_copy(update={"host": resolved_host})}
            )
        if connection.kind == "redis":
            redis_pool_kwargs: dict[str, Any] = {
                "host": resolved_host or "",
                "port": config.port,
                "db": config.redis_database,
                "username": credential.username,
                "password": credential.password,
                "socket_connect_timeout": config.connect_timeout_seconds,
                "socket_timeout": config.read_timeout_seconds,
                "max_connections": config.capacity("redis"),
                "decode_responses": False,
                "allowed_hosts": self.allowed_hosts,
            }
            if config.tls:
                redis_pool_kwargs["ssl_ca_certs"] = ca_file
                redis_pool_kwargs["tls_context"] = tls_context
            redis_pool: Any = RedisConnectionPool(
                connection_class=(
                    _GuardedRedisSSLConnection if config.tls else _GuardedRedisConnection
                ),
                **redis_pool_kwargs,
            )
            redis_client = Redis(connection_pool=redis_pool)
            redis_client.auto_close_connection_pool = True
            return PoolResource(
                redis=redis_client,
                credential_generation=credential.generation,
            )
        if connection.kind == "kafka":
            protocol = config.kafka_security_protocol
            if protocol.startswith("SASL") and not credential.username:
                raise DomainError("KAFKA_CREDENTIAL_REQUIRED", "Kafka SASL 连接需要用户名和密码")
            producer = AIOKafkaProducer(
                bootstrap_servers=resolved_bootstrap,
                security_protocol=protocol,
                ssl_context=tls_context,
                sasl_mechanism=config.kafka_sasl_mechanism,
                sasl_plain_username=credential.username,
                sasl_plain_password=credential.password,
                request_timeout_ms=int(config.read_timeout_seconds * 1000),
                enable_idempotence=True,
                acks="all",
                max_request_size=16777216,
            )
            # Kafka 集群元数据可能下发与 bootstrap 不同的 broker 主机名。
            # 无论明文还是 TLS，start 前均安装 PinnedKafkaClient，保证 bootstrap、
            # 元数据刷新和重连均通过 SSRF 校验并保留 TLS 主机名身份。
            client = getattr(producer, "client", None)
            if client is not None:
                pin_kafka_client(client, self.allowed_hosts)
            try:
                async with asyncio.timeout(config.connect_timeout_seconds):
                    await producer.start()
            except BaseException:
                if cleanup_deadline is None:
                    await producer.stop()
                else:
                    try:
                        async with asyncio.timeout_at(cleanup_deadline):
                            await producer.stop()
                    except Exception:
                        # 部分创建从未成功交付；预算耗尽仍保留原失败，不能无限等清理。
                        pass
                raise
            return PoolResource(producer=producer, credential_generation=credential.generation)
        if connection.kind in {"http", "clickhouse"}:
            client_verify: ssl.SSLContext | Literal[False] = tls_context or False
            client_limits = httpx.Limits(
                max_connections=config.capacity("http"),
                max_keepalive_connections=config.http_max_keepalive_connections
                if config.http_max_keepalive_connections is not None
                else min(config.pool_size, config.capacity("http")),
                keepalive_expiry=config.keepalive_expiry_seconds,
            )
            pinned_transport = PinnedHTTPTransport(
                http_pins,
                origin=config.base_url if connection.kind == "http" else None,
                allowed_hosts=self.allowed_hosts,
                transport=httpx.AsyncHTTPTransport(
                    verify=client_verify, limits=client_limits, trust_env=False
                ),
            )
            client_headers = dict(credential.headers)
            if connection.kind == "clickhouse" and config.host:
                client_headers["Host"] = format_host_header(
                    config.host,
                    config.port,
                    default_port=443 if config.tls else 80,
                )
            return PoolResource(
                http_transport=pinned_transport,
                websocket_ssl_context=tls_context if https else None,
                allowed_hosts=self.allowed_hosts if connection.kind == "http" else None,
                client=httpx.AsyncClient(
                    base_url=(str(httpx.URL(
                        scheme="https" if config.tls else "http",
                        host=resolved_host or "", port=config.port,
                    )) if connection.kind == "clickhouse" else config.base_url or ""),
                    headers=client_headers,
                    auth=(credential.username, credential.password or "")
                    if credential.username
                    else None,
                    verify=client_verify,
                    timeout=httpx.Timeout(
                        config.read_timeout_seconds,
                        connect=config.connect_timeout_seconds,
                        pool=config.pool_timeout_seconds,
                        write=config.write_timeout_seconds or config.read_timeout_seconds,
                    ),
                    limits=client_limits,
                    follow_redirects=False,
                    trust_env=False,
                    transport=pinned_transport,
                )
            )
        if connection.kind == "postgresql":
            # 外部PostgreSQL使用独立驱动及只读事务，不能落入MySQL的握手或参数语义。
            # 每次建连/重连均在 outbound_dns_policy 上下文中拨号，同时保留原始域名供
            # asyncpg 发送 TLS SNI 与证书主机名校验。
            pg_ssl: ssl.SSLContext | Literal[False] = tls_context or False
            url = URL.create("postgresql+asyncpg", username=credential.username,
                             password=credential.password, host=resolved_host, port=config.port,
                             database=config.database)
            allowed_hosts = self.allowed_hosts

            async def connect_postgresql() -> object:
                import asyncpg

                with outbound_dns_policy(allowed_hosts):
                    return await asyncpg.connect(
                        host=resolved_host,
                        port=config.port,
                        user=credential.username,
                        password=credential.password,
                        database=config.database,
                        timeout=config.connect_timeout_seconds,
                        command_timeout=config.read_timeout_seconds,
                        ssl=pg_ssl,
                    )

            return PoolResource(engine=create_async_engine(
                url, pool_size=config.pool_size, max_overflow=config.max_overflow,
                pool_timeout=config.pool_timeout_seconds, pool_recycle=config.pool_recycle_seconds,
                pool_pre_ping=config.pool_pre_ping, isolation_level="SERIALIZABLE",
                execution_options={"postgresql_readonly": True}, hide_parameters=True,
                async_creator=connect_postgresql,
            ), credential_generation=credential.generation)
        if connection.kind == "sqlserver":
            # SQL Server 通过 aioodbc 的 pyodbc 适配器连接。ODBC 驱动的 TLS
            # 校验由系统证书库负责，不能把平台 ca_file 当作连接字符串拼接进去。
            # 默认使用微软 ODBC Driver 18，服务启动前必须安装该驱动及 unixODBC。
            # 明确拒绝空凭据，避免 pyodbc 将缺失用户名改写成
            # Trusted_Connection=Yes 并意外启用宿主机集成认证。
            if not credential.username or not credential.password:
                raise DomainError("SQLSERVER_CREDENTIAL_REQUIRED", "SQL Server 需要用户名和密码", 422)
            # Passing ``database=None`` through SQLAlchemy's mssql+aioodbc
            # URL makes the dialect fall back to ``dsn=<host>`` and silently
            # drops DRIVER/Server.  Build an explicit ODBC connect string so
            # an omitted default catalog keeps the server and driver intact.
            def odbc_value(value: str) -> str:
                if any(character in value for character in "\x00\r\n"):
                    raise DomainError(
                        "INVALID_CREDENTIAL",
                        "SQL Server 连接参数或凭据不能包含 NUL 或换行控制字符",
                        422,
                    )
                return "{" + value.replace("}", "}}") + "}"

            # The braces must enclose the complete Server value.  Bracing only
            # the host leaves `,port` outside the ODBC value and is rejected by
            # unixODBC/Driver 18 for hosts containing punctuation.
            server = odbc_value(f"{resolved_host or ''},{config.port}")
            connect_string = (
                f"DRIVER={odbc_value('ODBC Driver 18 for SQL Server')};"
                f"Server={server};"
                + (f"Database={odbc_value(config.database)};" if config.database else "")
                + f"UID={odbc_value(credential.username)};PWD={odbc_value(credential.password)};"
                f"Encrypt={'yes' if config.tls else 'no'};"
                f"TrustServerCertificate={'no' if config.tls else 'yes'};"
                + (f"HostNameInCertificate={odbc_value(config.host or '')};" if config.tls else "")
                + "ApplicationIntent=ReadOnly;"
            )
            url = URL.create(
                "mssql+aioodbc",
                query={"driver": "ODBC Driver 18 for SQL Server"},
            )

            async def connect_sqlserver() -> object:
                # Keep the credential-bearing ODBC string in the creator
                # closure.  Putting it in URL.query would make
                # ``render_as_string(hide_password=True)`` expose PWD.
                import aioodbc

                return await aioodbc.connect(
                    dsn=connect_string,
                    timeout=max(1, math.ceil(config.connect_timeout_seconds)),
                )

            engine = create_async_engine(
                url,
                pool_size=config.pool_size,
                max_overflow=config.max_overflow,
                pool_timeout=config.pool_timeout_seconds,
                pool_recycle=config.pool_recycle_seconds,
                pool_pre_ping=config.pool_pre_ping,
                async_creator=connect_sqlserver,
                isolation_level="READ COMMITTED",
                hide_parameters=True,
            )
            _attach_sqlserver_query_timeout(engine, config.read_timeout_seconds)
            return PoolResource(engine=engine, credential_generation=credential.generation)
        url = URL.create(
            "mysql+asyncmy",
            username=credential.username,
            password=credential.password,
            host=resolved_host,
            port=config.port,
            database=config.database,
        )
        connect_args: dict[str, object] = {
            "connect_timeout": config.connect_timeout_seconds,
            "read_timeout": config.read_timeout_seconds,
        }
        if config.tls:
            connect_args["ssl"] = tls_context
        return PoolResource(
            engine=create_async_engine(
                url,
                pool_size=config.pool_size,
                max_overflow=config.max_overflow,
                pool_timeout=config.pool_timeout_seconds,
                pool_recycle=config.pool_recycle_seconds,
                pool_pre_ping=config.pool_pre_ping,
                connect_args=connect_args,
                isolation_level="AUTOCOMMIT" if connection.kind in {"doris", "starrocks"} else "READ COMMITTED",
                async_creator=lambda: self._connect_single_statement(
                    pinned_connection,
                    credential,
                    self.trusted_ca_dir,
                    self.allowed_hosts,
                    tls_context=tls_context,
                ),
                hide_parameters=True,
            ),
            credential_generation=credential.generation,
        )

    @staticmethod
    async def _connect_single_statement(
        connection: ConnectionSnapshot,
        credential: Credential,
        trusted_ca_dir: str | None = None,
        allowed_hosts: tuple[str, ...] = (),
        *,
        tls_context: ssl.SSLContext | None = None,
    ) -> asyncmy.Connection:
        """锁版 asyncmy 默认开启多语句；握手前清除该能力以支持完整复合 DDL。

        此适配只影响外部来源。锁版驱动内部字段集中在此协议适配点，避免按分号切割
        存储过程等合法语句；升级驱动必须运行多语句与复合 DDL 的真实回归。
        显式Doris主版本在新物理连接交付前通过普通账号只读变量校验；未声明时
        不增加网络观察，版本不符时关闭本连接，不会发送调用方的业务SQL。
        """
        config = connection.config
        if config.tls and tls_context is None:
            ca_file = await asyncio.to_thread(resolve_trusted_ca_file, config.ca_file, trusted_ca_dir)
            tls_context = await asyncio.to_thread(ssl.create_default_context, cafile=ca_file)
        handle = asyncmy.Connection(
            user=credential.username,
            password=credential.password or "",
            host=config.host,
            port=config.port or 3306,
            database=config.database,
            connect_timeout=config.connect_timeout_seconds,
            read_timeout=config.read_timeout_seconds,
            ssl=tls_context,
            client_flag=CLIENT.FOUND_ROWS,
        )
        # asyncmy 0.2.17 在构造器强制 OR MULTI_STATEMENTS，连接前必须显式清除。
        handle._client_flag &= ~CLIENT.MULTI_STATEMENTS  # type: ignore[attr-defined]
        try:
            with outbound_dns_policy(allowed_hosts):
                await handle.connect()
            if connection.kind == "doris" and config.doris_version is not None:
                # 每个新物理连接只核验一次；旧未声明配置不增加I/O或更改原快照。
                # 普通账号可读变量即可证明构建，不要求管理员SHOW节点元数据权限。
                async with handle.cursor() as cursor:
                    await cursor.execute(DorisVersionProtocol.QUERY)
                    row = await cursor.fetchone()
                validate_doris_version(row[0] if row else None, config.doris_version)
        except BaseException:
            handle.close()
            raise
        return handle


@dataclass(frozen=True)
class PoolKey:
    """不同租户、版本、凭据或用途绝不共用池。"""

    tenant_id: str
    connection_id: str
    revision: int
    credential_generation: str
    workload: str


@dataclass
class PoolEntry:
    """租约计数覆盖排空期间，旧池仍计入预算直到真正关闭。"""

    resource: PoolResource | None
    capacity: int
    semaphore: asyncio.Semaphore
    config_digest: str
    source_limit: int = 200
    concurrency_limit: int = 200
    drain_timeout: float = 30
    holders: dict[asyncio.Task[object], int] = field(default_factory=dict)
    drain_task: asyncio.Task[None] | None = None
    creation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    close_task: asyncio.Task[bool] | None = None
    leases: int = 0
    waiting: int = 0
    wait_seconds: float = 0
    timeouts: int = 0
    draining: bool = False
    last_used: float = field(default_factory=time.monotonic)
    instance_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    source_calls: int = 0
    source_active: int = 0
    source_seconds: float = 0
    source_max_seconds: float = 0
    source_errors: int = 0
    source_cancelled: int = 0


class PoolRegistry:
    """组合工厂与注册表；不可在 fork 后或其他事件循环中继续使用。"""

    def __init__(
        self,
        credentials: CredentialResolver,
        options: PoolOptions | None = None,
        factory: PoolFactory | None = None,
        *,
        metrics: MetricsRecorder | None = None,
        authorization: LeaseAuthorization | None = None,
    ) -> None:
        self._metrics = metrics if metrics is not None else NullMetrics()
        self._credentials = credentials
        self._authorization = authorization
        self._options = options or PoolOptions()
        if self._options.max_pools < 1 or any(
            value < 1 for value in self._options.workload_connections.values()
        ):
            raise ValueError("连接池预算必须为正数")
        self._factory = factory or DefaultPoolFactory()
        self._pid = os.getpid()
        self.process_identity = ProcessIdentity(
            hostname=socket.gethostname(), pid=self._pid, instance_id=uuid.uuid4().hex
        )
        self._last_metrics_at = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._entries: dict[PoolKey, PoolEntry] = {}
        self._sources: dict[tuple[str, str], SourceGate] = {}
        self._closed = False
        self._waiting = 0
        self._wait_seconds = 0.0
        self._timeouts = 0

    def _check_owner(self, *, allow_closed: bool = False) -> None:
        loop = asyncio.get_running_loop()
        if self._pid != os.getpid() or (self._loop is not None and self._loop is not loop):
            raise DomainError("POOL_OWNER_MISMATCH", "连接池不能跨进程或事件循环复用")
        self._loop = loop
        if self._closed and not allow_closed:
            raise DomainError("POOL_CLOSED", "连接池注册表已关闭")

    def _capacity_to_free(
        self, key: PoolKey, connection: ConnectionSnapshot
    ) -> tuple[PoolKey, PoolEntry] | None:
        """仅为新池腾出预算。预留中和关闭中的池均占用来源、用途和进程额度。"""
        capacity = connection.config.capacity(connection.kind)
        source_entries = [
            (other, entry)
            for other, entry in self._entries.items()
            if (other.tenant_id, other.connection_id) == (key.tenant_id, key.connection_id)
        ]
        source_limit = min(
            [
                connection.config.source_max_connections,
                *(entry.source_limit for _, entry in source_entries),
            ]
        )
        source_full = sum(entry.capacity for _, entry in source_entries) + capacity > source_limit
        budget = self._options.workload_connections.get(key.workload, 0)
        usage = sum(
            entry.capacity
            for other, entry in self._entries.items()
            if other.workload == key.workload
        )
        if source_full or usage + capacity > budget:
            # 有压力时优先回收同来源的旧修订，等待已在关闭的相关资源也可释放其额度。
            candidates = [
                (other, entry)
                for other, entry in source_entries
                if not entry.leases
                and (entry.draining or other.revision != key.revision)
                and (source_full or other.workload == key.workload)
            ]
            if not candidates and not source_full:
                candidates = [
                    (other, entry)
                    for other, entry in self._entries.items()
                    if not entry.leases
                    and other.workload == key.workload
                    and (entry.draining or len(self._entries) >= self._options.max_pools)
                ]
            if not candidates:
                if source_full:
                    raise DomainError("SOURCE_POOL_BUDGET_EXCEEDED", "来源总连接预算不足", 503)
                raise DomainError("POOL_BUDGET_EXCEEDED", "连接池预算不足", 503)
        elif len(self._entries) >= self._options.max_pools:
            candidates = [
                (other, entry) for other, entry in self._entries.items() if not entry.leases
            ]
            if not candidates:
                raise DomainError("POOL_BUDGET_EXCEEDED", "连接池预算不足", 503)
        else:
            return None
        return min(candidates, key=lambda pair: (not pair[1].draining, pair[1].last_used))

    async def _reserve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> tuple[PoolKey, PoolEntry, Credential]:
        """同一事件循环中同步查找并预留容量；等待实际回收后重新解析凭据、检查预算。"""
        from agent_platform.modules.policies.compiler import content_digest

        config_digest = content_digest(connection.model_dump(mode="json"))
        eviction_deadline: float | None = None
        while True:
            self._check_owner()
            credential = await self._credentials.resolve(connection, context)
            self._check_owner()
            key = PoolKey(
                context.tenant_id,
                connection.id,
                connection.revision,
                credential.generation,
                context.workload,
            )
            now = time.monotonic()
            for old_key, old in list(self._entries.items()):
                rotated = (
                    old_key.connection_id == key.connection_id
                    and old_key.tenant_id == key.tenant_id
                    and old_key.credential_generation != key.credential_generation
                )
                if rotated or (not old.leases and now - old.last_used > self._options.idle_seconds):
                    self._mark_draining(old)
                if old.draining and not old.leases:
                    self._close_idle(old_key, old)
            victim: tuple[PoolKey, PoolEntry] | None
            entry = self._entries.get(key)
            if entry is not None:
                if entry.config_digest != config_digest:
                    raise DomainError("CONNECTION_REVISION_CONFLICT", "同一连接版本配置不一致", 409)
                if not entry.draining:
                    return key, entry, credential
                if entry.leases:
                    raise DomainError("POOL_DRAINING", "连接池正在排空", 503)
                victim = (key, entry)
            else:
                victim = self._capacity_to_free(key, connection)
                if victim is None:
                    config = connection.config
                    capacity = config.capacity(connection.kind)
                    entry = PoolEntry(
                        None,
                        capacity,
                        asyncio.Semaphore(capacity),
                        config_digest,
                        source_limit=config.source_max_connections,
                        concurrency_limit=config.source_max_concurrency,
                        drain_timeout=config.drain_timeout_seconds,
                    )
                    self._entries[key] = entry
                    return key, entry, credential
            # 竞争者可能先占新释放的容量；所有淘汰等待共享一个预算，关闭任务独立继续。
            if eviction_deadline is None:
                eviction_deadline = (
                    asyncio.get_running_loop().time() + connection.config.pool_timeout_seconds
                )
            try:
                async with asyncio.timeout_at(eviction_deadline):
                    released = await asyncio.shield(self._close_idle(*victim))
            except TimeoutError as error:
                self._timeouts += 1
                raise DomainError("POOL_TIMEOUT", "等待连接池释放容量超时", 503) from error
            if not released:
                raise DomainError("POOL_DRAINING", "连接池关闭尚未确认，容量仍被占用", 503)

    @asynccontextmanager
    async def lease(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> AsyncGenerator[PoolResource, None]:
        """取得有界租约；同一池只启动一次，不同来源的创建和归还可以独立推进。"""
        holder = asyncio.current_task()
        if holder is None:
            raise RuntimeError("租约必须运行在 asyncio task 中")
        key, entry, credential = await self._reserve(connection, context)
        # 预留返回到登记持有者之间没有 await；只有 owner 事件循环可访问本注册表。
        entry.leases += 1
        entry.holders[holder] = entry.holders.get(holder, 0) + 1
        source_key = (key.tenant_id, key.connection_id)
        source = self._sources.setdefault(source_key, SourceGate(entry.concurrency_limit))
        source.resize(
            min(
                item.concurrency_limit
                for pool_key, item in self._entries.items()
                if (pool_key.tenant_id, pool_key.connection_id) == source_key
            )
        )
        creation_locked = False
        acquired = False
        source_acquired = False
        started = time.monotonic()
        metric_labels = SourceLabels(
            source_kind=SourceKind(connection.kind),
            workload=Workload(context.workload) if context.workload in Workload else Workload.OTHER,
            outcome=Outcome.SUCCESS,
        )
        wait_outcome = Outcome.SUCCESS
        self._waiting += 1
        entry.waiting += 1
        try:
            try:
                async with asyncio.timeout(connection.config.pool_timeout_seconds):
                    await source.acquire()
                    source_acquired = True
                    await entry.semaphore.acquire()
                    acquired = True
                    if entry.resource is None:
                        await entry.creation_lock.acquire()
                        creation_locked = True
            except asyncio.CancelledError:
                wait_outcome = Outcome.CANCELLED
                raise
            except TimeoutError as error:
                wait_outcome = Outcome.TIMEOUT
                self._timeouts += 1
                entry.timeouts += 1
                raise DomainError("POOL_TIMEOUT", "等待连接池超时", 503) from error
            finally:
                self._waiting -= 1
                entry.waiting -= 1
                elapsed = time.monotonic() - started
                entry.wait_seconds += elapsed
                self._wait_seconds += elapsed
                self._observe(
                    MetricName.POOL_WAIT_SECONDS,
                    replace(metric_labels, outcome=wait_outcome),
                    elapsed,
                )
            if entry.draining:
                raise DomainError("POOL_DRAINING", "等待期间连接被撤换", 503)
            if creation_locked:
                try:
                    if entry.resource is None:
                        entry.resource = await self._factory.create(connection, credential)
                except BaseException:
                    self._mark_draining(entry)
                    raise
                finally:
                    entry.creation_lock.release()
                    creation_locked = False
            if entry.resource is not None and entry.resource.http_transport is not None:
                await entry.resource.http_transport.prepare()
            if self._authorization is not None:
                await self._authorization.check(context, connection)
            if entry.draining:
                raise DomainError("POOL_DRAINING", "建连或授权复验期间连接被撤换", 503)
            if entry.resource is None:
                raise RuntimeError("未创建的池不能交付租约")
            source_started = time.monotonic()
            entry.source_active += 1
            outcome = Outcome.SUCCESS
            try:
                yield entry.resource
            except asyncio.CancelledError:
                outcome = Outcome.CANCELLED
                entry.source_cancelled += 1
                raise
            except BaseException:
                outcome = Outcome.ERROR
                entry.source_errors += 1
                raise
            finally:
                duration = time.monotonic() - source_started
                entry.source_active -= 1
                entry.source_calls += 1
                entry.source_seconds += duration
                entry.source_max_seconds = max(entry.source_max_seconds, duration)
                self._observe(MetricName.SOURCE_CALLS, replace(metric_labels, outcome=outcome), 1)
                self._observe(
                    MetricName.SOURCE_SECONDS, replace(metric_labels, outcome=outcome), duration
                )
        finally:
            if acquired:
                entry.semaphore.release()
            if source_acquired:
                source.release()
            if creation_locked:
                entry.creation_lock.release()
            entry.leases -= 1
            entry.holders[holder] -= 1
            if not entry.holders[holder]:
                del entry.holders[holder]
            entry.last_used = time.monotonic()
            if not entry.leases and (entry.draining or entry.resource is None):
                closing = self._close_idle(key, entry)
                # 已在传播取消（包括操作截止）时无需等慢关闭；任务仍归注册表持有并占用额度。
                if not holder.cancelling():
                    await asyncio.shield(closing)
            self.emit_metrics()

    def _observe(self, name: MetricName, labels: SourceLabels, value: float) -> None:
        """复用租约计时，不记录地址/ID；外层deadline在此只表现为取消。"""
        self._metrics.observe(Observation(name=name, value=value, labels=labels))

    def _mark_draining(self, entry: PoolEntry) -> None:
        """第一次观察到撤换即开始有界排空；取消只负责停止 I/O，归还后才释放额度。"""
        if not entry.draining:
            entry.draining = True
            if entry.leases:
                entry.drain_task = asyncio.create_task(self._expire_drain(entry))

    async def _expire_drain(self, entry: PoolEntry) -> None:
        await asyncio.sleep(entry.drain_timeout)
        for holder in tuple(entry.holders):
            holder.cancel("连接池排空期限已到")

    def _close_idle(self, key: PoolKey, entry: PoolEntry) -> asyncio.Task[bool]:
        """同步标记排空并共享关闭任务；一个等待者取消不影响实际回收。"""
        self._mark_draining(entry)
        if entry.close_task is None or entry.close_task.done():
            entry.close_task = asyncio.create_task(self._remove_entry(key, entry))
        return entry.close_task

    async def _remove_entry(self, key: PoolKey, entry: PoolEntry) -> bool:
        """关闭期间条目继续占用预算；成功后在同一事件循环内原子释放容量与门禁。"""
        if entry.drain_task is not None:
            entry.drain_task.cancel()
        try:
            if entry.resource is not None:
                async with asyncio.timeout(entry.drain_timeout):
                    await entry.resource.close()
        except Exception:
            logging.getLogger(__name__).warning("连接池关闭未完成，保留容量并在后续回收时重试")
            return False
        self._emit_entry(key, entry, final=True)
        self._entries.pop(key, None)
        source_key = (key.tenant_id, key.connection_id)
        remaining = [
            item
            for pool_key, item in self._entries.items()
            if (pool_key.tenant_id, pool_key.connection_id) == source_key
        ]
        gate = self._sources.get(source_key)
        if gate is not None:
            if remaining:
                gate.resize(min(item.concurrency_limit for item in remaining))
            elif not gate.active:
                self._sources.pop(source_key, None)

        return True

    async def _drain_entries(self, entries: list[tuple[PoolKey, PoolEntry]]) -> None:
        """先标记所有匹配项，再等待空闲资源关闭；活跃租约仍按各自排空期限归还。"""
        closing = []
        for key, entry in entries:
            self._mark_draining(entry)
            if not entry.leases:
                closing.append(asyncio.shield(self._close_idle(key, entry)))
        if closing:
            await asyncio.gather(*closing)

    async def drain(self, tenant_id: str, connection_id: str) -> None:
        """撤换指定连接的现有池；调用者先撤销 resolver 授权以阻止重建。"""
        self._check_owner()
        await self._drain_entries(
            [
                (key, entry)
                for key, entry in self._entries.items()
                if key.tenant_id == tenant_id and key.connection_id == connection_id
            ]
        )

    def metrics(
        self, tenant_id: str | None = None, connection_id: str | None = None
    ) -> dict[str, int | float]:
        """管理端必须传租户过滤；无过滤形式仅供内部进程监控使用。"""
        entries = [
            entry
            for key, entry in self._entries.items()
            if (tenant_id is None or key.tenant_id == tenant_id)
            and (connection_id is None or key.connection_id == connection_id)
        ]
        filtered = tenant_id is not None or connection_id is not None
        return {
            "pools": len(entries),
            "leases": sum(entry.leases for entry in entries),
            "capacity": sum(entry.capacity for entry in entries),
            "waiting": sum(entry.waiting for entry in entries) if filtered else self._waiting,
            "wait_seconds": sum(entry.wait_seconds for entry in entries)
            if filtered
            else self._wait_seconds,
            "timeouts": sum(entry.timeouts for entry in entries) if filtered else self._timeouts,
            "source_calls": sum(entry.source_calls for entry in entries),
            "source_active": sum(entry.source_active for entry in entries),
            "source_seconds": sum(entry.source_seconds for entry in entries),
            "source_max_seconds": max((entry.source_max_seconds for entry in entries), default=0),
            "source_errors": sum(entry.source_errors for entry in entries),
            "source_cancelled": sum(entry.source_cancelled for entry in entries),
        }

    @property
    def metrics_interval_seconds(self) -> float:
        """供进程宿主决定周期采集间隔，不暴露可修改的预算对象。"""
        return self._options.metrics_interval_seconds

    def set_process_role(self, role: Literal["api_or_embedded", "worker"]) -> None:
        """仅由装配层标识进程角色；不包含用户可控的执行身份。"""
        self.process_identity = self.process_identity.model_copy(update={"role": role})

    def snapshots(
        self, tenant_id: str | None = None, connection_id: str | None = None
    ) -> list[PoolMetricsSnapshot]:
        """同步复制当前有界池计数；跨租户 API 必须传入可信过滤值。"""
        return [
            self._snapshot(key, entry)
            for key, entry in self._entries.items()
            if (tenant_id is None or key.tenant_id == tenant_id)
            and (connection_id is None or key.connection_id == connection_id)
        ]

    def _snapshot(self, key: PoolKey, entry: PoolEntry, final: bool = False) -> PoolMetricsSnapshot:
        driver_pool = (
            entry.resource.engine.sync_engine.pool
            if entry.resource is not None and entry.resource.engine is not None
            else None
        )
        return PoolMetricsSnapshot(
            driver_checked_out=driver_pool.checkedout()
            if isinstance(driver_pool, QueuePool)
            else None,
            driver_idle=driver_pool.checkedin() if isinstance(driver_pool, QueuePool) else None,
            collected_at=datetime.now(UTC),
            process=self.process_identity,
            pool_instance_id=entry.instance_id,
            tenant_id=key.tenant_id,
            connection_id=key.connection_id,
            revision=key.revision,
            workload=key.workload,
            capacity=entry.capacity,
            leases=entry.leases,
            waiting=entry.waiting,
            wait_seconds=entry.wait_seconds,
            pool_timeouts=entry.timeouts,
            source_calls=entry.source_calls,
            source_active=entry.source_active,
            source_seconds=entry.source_seconds,
            source_max_seconds=entry.source_max_seconds,
            source_errors=entry.source_errors,
            source_cancelled=entry.source_cancelled,
            draining=entry.draining,
            final=final,
        )

    def _emit_entry(self, key: PoolKey, entry: PoolEntry, final: bool = False) -> None:
        if self._options.metrics_enabled:
            self._snapshot(key, entry, final).emit()

    def emit_metrics(self) -> None:
        """按间隔输出每池快照；数据来自当前进程，不声称集群全量或持续心跳。"""
        now = time.monotonic()
        if (
            not self._options.metrics_enabled
            or now - self._last_metrics_at < self._options.metrics_interval_seconds
        ):
            return
        self._last_metrics_at = now
        for key, entry in self._entries.items():
            self._emit_entry(key, entry)

    async def close(self) -> None:
        """停止新租约；重复关闭可继续等待取消或超时后尚待回收的空闲资源。"""
        self._check_owner(allow_closed=True)
        self._closed = True
        await self._drain_entries(list(self._entries.items()))
