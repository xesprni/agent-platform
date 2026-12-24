"""出站网络与受控 CA 文件边界。

用户可配置的 HTTP/MCP 目标不能仅依赖 URL 字符串校验。连接前会解析全部
地址，允许受控的非公网私有地址类别，同时硬阻断回环、链路本地、云元数据、
未指定、广播/组播和明确的特殊用途保留网段。CA 文件只允许位于部署指定的
真实目录内，防止配置读取任意文件。
"""

from __future__ import annotations

import asyncio
import functools
import ipaddress
import os
import re
import socket
from collections.abc import Iterable, Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

import httpx

from agent_platform.shared.contracts import DomainError

# AWS/GCP/Azure 等常见元数据端点。169.254.169.254 已由 link-local 规则覆盖，
# 显式列出 IPv6 变体以避免不同 Python/ipaddress 版本的分类差异。
IPAddress = IPv4Address | IPv6Address

# 域名和解析后的地址都要校验，防止在不同出站适配器间留下例外。
_METADATA_HOSTS: Final = frozenset({
    "metadata", "metadata.google.internal", "metadata.google", "instance-data",
    "instance-data.ec2.internal", "metadata.azure.internal", "metadata.aws.internal",
    "metadata.tencentyun.com", "metadata.aliyun.com",
})
_METADATA_ADDRESSES: Final[frozenset[IPAddress]] = frozenset({
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
})
_IPV4_BROADCAST = ipaddress.ip_address("255.255.255.255")

# Python 的 ``is_private`` 覆盖 RFC1918、IPv6 ULA、RFC2544 benchmarking
# 网段以及其他非公网私有网段。下面这些地址即使被 Python 分类为 private，
# 也不应成为用户可配置出站目标。它们属于本机、链路、文档或协议保留用途。
_SPECIAL_USE_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)

_SCOPED_RESOLVER_STATE = "_agent_platform_scoped_resolver"
_ACTIVE_OUTBOUND_ALLOWLIST: ContextVar[tuple[str, ...] | None] = ContextVar(
    "_agent_platform_outbound_allowlist",
    default=None,
)
# 仅匹配 POSIX inet_aton 可接受的非规范 IPv4（纯整数、十六进制、八进制、短点分）；
# 不误杀如 cafe.de、ab.cd、feed.be、dead.beef、0x.example.com 等合法域名。
_NON_CANONICAL_IPV4_RE = re.compile(
    r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}"
)


def _strip_brackets(value: str) -> str:
    if value.startswith("[") and value.endswith("]"):
        return value[1:-1]
    return value


def _normalized_allowlist(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(_strip_brackets(value.strip().lower().rstrip(".")) for value in values if value.strip())


def _allowlisted_networks(allowlist: tuple[str, ...]) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in allowlist:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _host_allowlisted(host: str, allowlist: tuple[str, ...]) -> bool:
    normalized_host = _strip_brackets(host.strip().lower().rstrip("."))
    return bool(normalized_host) and normalized_host in allowlist


def _in_networks(
    address: IPAddress,
    networks: Iterable[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(address in network for network in networks)


def _hard_blocked_address(address: IPAddress) -> bool:
    """拒绝不能作为用户可配置出站目标的特殊地址。

    ``ipaddress`` 对 IPv4-mapped IPv6 地址的分类在不同 Python 版本上略有
    差异，因此先按映射后的 IPv4 地址复核，避免 ``::ffff:127.0.0.1`` 等
    文字形式绕过本机边界。
    """
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        return _hard_blocked_address(mapped)
    return (
        address in _METADATA_ADDRESSES
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or address == _IPV4_BROADCAST
        or _in_networks(address, _SPECIAL_USE_NETWORKS)
    )


def _controlled_non_global_address(address: IPAddress) -> bool:
    """判断是否属于可用于受控连接/资源的非公网地址类别。"""
    return not address.is_global and not _hard_blocked_address(address)


def _allowlisted(host: str, addresses: Iterable[IPAddress], allowlist: tuple[str, ...]) -> bool:
    """判断主机名或全部解析地址是否命中部署显式的 allowlist。

    先物化解析地址，避免多条 CIDR 规则重复消费迭代器；同时允许双栈/多网段
    场景下每个解析地址分别命中任一白名单网段（全部地址均须受控）。
    """
    if _host_allowlisted(host, allowlist):
        return True
    resolved = tuple(addresses)
    if not resolved:
        return False
    networks = _allowlisted_networks(allowlist)
    if not networks:
        return False
    return all(any(address in network for network in networks) for address in resolved)


def _all_addresses_allowed(
    host: str,
    addresses: Iterable[IPAddress],
    allowlist: tuple[str, ...],
) -> bool:
    """所有解析地址都必须属于公网或安全的非公网私有类别。

    显式 CIDR 仍可放行额外的非全球地址，例如运营方明确管理的共享地址。
    绝不允许 allowlist 覆盖硬阻断的特殊用途地址，也不因主机名命中 allowlist
    而跳过逐地址检查，从而保留 DNS rebinding 防护。
    """
    resolved = tuple(addresses)
    if not resolved:
        return False
    networks = _allowlisted_networks(allowlist)
    return all(
        (
            not _hard_blocked_address(address)
            and (
                address.is_global
                or _controlled_non_global_address(address)
                or any(address in network for network in networks)
            )
        )
        for address in resolved
    )


def _unsafe_address(address: IPAddress) -> bool:
    """拒绝所有可用于访问本机、内网或元数据服务的特殊地址。"""
    return _hard_blocked_address(address) or not address.is_global


def parse_host_port(address: str, *, default_port: int) -> tuple[str, int]:
    """解析 host[:port]、[IPv6][:port] 或裸 IPv6 地址，非法端口统一抛 DomainError。"""
    text = address.strip()
    if not text:
        raise DomainError("INVALID_ENDPOINT", "出站地址不能为空", 422)
    if text.startswith("["):
        closing = text.find("]")
        if closing <= 1:
            raise DomainError("INVALID_ENDPOINT", "出站 IPv6 地址缺少有效括号", 422)
        host = text[1:closing]
        rest = text[closing + 1 :]
        if not rest:
            port = default_port
        elif rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
        else:
            raise DomainError("INVALID_ENDPOINT", "出站地址端口无效", 422)
    else:
        if "]" in text:
            raise DomainError("INVALID_ENDPOINT", "出站地址格式无效", 422)
        # 裸 IPv6（含多个冒号且无括号）按整串主机加默认端口处理。
        if text.count(":") > 1:
            try:
                ipaddress.ip_address(text)
            except ValueError as error:
                raise DomainError("INVALID_ENDPOINT", "出站地址格式无效", 422) from error
            host, port = text, default_port
        elif ":" in text:
            host, raw_port = text.rsplit(":", 1)
            if not host or not raw_port.isdigit():
                raise DomainError("INVALID_ENDPOINT", "出站地址端口无效", 422)
            port = int(raw_port)
        else:
            host, port = text, default_port
    if not host or not 1 <= port <= 65535:
        raise DomainError("INVALID_ENDPOINT", "出站地址或端口超出有效范围", 422)
    return host, port


def format_host_port(host: str, port: int) -> str:
    """按主机类型格式化 host:port，IPv6 自动添加方括号。"""
    bare = _strip_brackets(host.strip())
    return f"[{bare}]:{port}" if ":" in bare else f"{bare}:{port}"


def format_host_header(host: str, port: int | None = None, *, default_port: int | None = None) -> str:
    """生成符合 RFC 9110 的 HTTP Host 头，IPv6 无论是否带端口均保留方括号。"""
    bare = _strip_brackets(host.strip())
    rendered = f"[{bare}]" if ":" in bare else bare
    if port is not None and port != default_port:
        return f"{rendered}:{port}"
    return rendered


def validate_url_syntax(value: str) -> str:
    """校验无凭据、无查询和片段的 HTTP(S) URL，返回原值。"""
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise DomainError("INVALID_ENDPOINT", "连接地址须为无凭据、无查询参数的 HTTP(S) 地址")
    try:
        # 触发端口范围校验，避免后续客户端以模糊错误处理非法值。
        _port = parsed.port
    except ValueError as error:
        raise DomainError("INVALID_ENDPOINT", "连接地址端口无效") from error
    return value


def validate_literal_host(host: str, allowlist: Iterable[str] = ()) -> None:
    """在不进行 DNS 的输入边界拒绝文字形式的特殊地址。"""
    raw = host.strip()
    if not raw:
        raise DomainError("INVALID_ENDPOINT", "出站地址不能为空", 422)
    if ("[" in raw or "]" in raw) and not (raw.startswith("[") and raw.endswith("]") and len(raw) > 2):
        raise DomainError("INVALID_ENDPOINT", "出站 IPv6 地址格式无效", 422)
    normalized = _strip_brackets(raw.lower().rstrip("."))
    entries = _normalized_allowlist(allowlist)
    if normalized in _METADATA_HOSTS:
        raise DomainError("SSRF_BLOCKED", "出站地址属于受限制的网络范围", 422)
    if normalized in {"localhost", "localhost.localdomain"} or normalized.endswith(".localhost"):
        if normalized in entries:
            return
        raise DomainError("SSRF_BLOCKED", "出站地址属于受限制的网络范围", 422)
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        # 拒绝十进制/十六进制/八进制/短点分 IPv4 变体，同时放行合法域名
        # （例如 cafe.de、ab.cd、feed.be、dead.beef、0x.example.com）。
        if _NON_CANONICAL_IPV4_RE.fullmatch(normalized):
            raise DomainError("SSRF_BLOCKED", "出站地址的文字IP格式不受支持", 422) from None
        return
    if normalized in entries and address.is_loopback:
        # 本机显式许可仍须通过连接前的全量地址复验。
        return
    if _hard_blocked_address(address):
        raise DomainError("SSRF_BLOCKED", "出站地址属于受限制的网络范围", 422)
    if _controlled_non_global_address(address) or _allowlisted(normalized, (address,), entries):
        return
    if _unsafe_address(address):
        raise DomainError("SSRF_BLOCKED", "出站地址属于受限制的网络范围", 422)


async def validate_resolved_host(
    host: str,
    port: int,
    *,
    allowlist: Iterable[str] = (),
) -> tuple[str, ...]:
    """解析裸主机名并校验全部地址，供数据库、Redis 和 Kafka 池复用。"""
    if not host or not host.strip():
        raise DomainError("INVALID_ENDPOINT", "出站地址不能为空", 422)
    entries = _normalized_allowlist(allowlist)
    validate_literal_host(host, entries)
    lookup_host = _strip_brackets(host.strip())
    try:
        records = await asyncio.to_thread(
            socket.getaddrinfo,
            lookup_host,
            port,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as error:
        raise DomainError("MCP_DNS_FAILED", "无法解析出站服务域名", 502) from error
    addresses = tuple(dict.fromkeys(ipaddress.ip_address(record[4][0]) for record in records))
    if not addresses:
        raise DomainError("MCP_DNS_FAILED", "出站服务未返回可连接地址", 502)
    if not _all_addresses_allowed(lookup_host, addresses, entries):
        raise DomainError("SSRF_BLOCKED", "出站地址解析到受限制的网络范围", 422)
    return tuple(str(address) for address in addresses)


def ensure_scoped_dns_guard() -> None:
    """在当前 asyncio 事件循环安装按 ContextVar 生效的出站 DNS 校验钩子。

    仅在调用方进入 ``outbound_dns_policy`` 上下文时拦截 ``loop.getaddrinfo``，
    不会影响同一事件循环上的平台 MySQL 业务库连接或本地监听套接字。
    保留驱动传入的原始主机名，因此 TLS SNI 与证书主机名校验（check_hostname=True）
    全程保持完整。uvloop 绕过 Python 层 getaddrinfo，需显式拒绝以避免静默失效。
    """
    loop = asyncio.get_running_loop()
    if loop.__class__.__module__.split(".", 1)[0] == "uvloop":
        raise DomainError(
            "DNS_PINNING_UNSUPPORTED",
            "启用 DNS 出站校验时必须使用 asyncio 事件循环",
            503,
        )
    if getattr(loop, _SCOPED_RESOLVER_STATE, None) is not None:
        return

    original: Any = loop.getaddrinfo

    @functools.wraps(original)
    async def checked_getaddrinfo(
        host: str | bytes | bytearray | None,
        port: int | str | None,
        *,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> Any:
        entries = _ACTIVE_OUTBOUND_ALLOWLIST.get()
        if entries is None or bool(flags & socket.AI_PASSIVE):
            return await original(
                host,
                port,
                family=family,
                type=type,
                proto=proto,
                flags=flags,
            )
        if isinstance(host, (bytes, bytearray)):
            try:
                host_str = bytes(host).decode("utf-8")
            except UnicodeDecodeError as error:
                raise DomainError("INVALID_ENDPOINT", "出站主机名编码无效", 422) from error
        elif isinstance(host, str):
            host_str = host
        else:
            raise DomainError("INVALID_ENDPOINT", "出站地址不能为空或无效类型", 422)
        if not host_str.strip() or "\x00" in host_str:
            raise DomainError("INVALID_ENDPOINT", "出站地址不能为空或包含非法字符", 422)
        # 在触发操作系统解析前先拦截文字形式的本地/内网地址。
        validate_literal_host(host_str, entries)
        records = await original(
            host,
            port,
            family=family,
            type=type,
            proto=proto,
            flags=flags,
        )
        addresses: tuple[IPAddress, ...] = tuple(
            dict.fromkeys(
                ipaddress.ip_address(str(record[4][0]))
                for record in records
                if record[4]
            )
        )
        if addresses and not _all_addresses_allowed(host_str, addresses, entries):
            raise DomainError("SSRF_BLOCKED", "出站地址解析到受限制的网络范围", 422)
        return records

    loop.getaddrinfo = checked_getaddrinfo  # type: ignore[assignment]
    setattr(loop, _SCOPED_RESOLVER_STATE, {"original": original})


@contextmanager
def outbound_dns_policy(allowlist: Iterable[str] = ()) -> Iterator[None]:
    """仅在当前异步上下文内启用出站 DNS SSRF 校验，不干扰平台内部连接。"""
    ensure_scoped_dns_guard()
    token = _ACTIVE_OUTBOUND_ALLOWLIST.set(_normalized_allowlist(allowlist))
    try:
        yield
    finally:
        _ACTIVE_OUTBOUND_ALLOWLIST.reset(token)


async def validate_resolved_target(
    value: str,
    *,
    allowlist: Iterable[str] = (),
) -> tuple[str, ...]:
    """解析 URL 主机并逐地址校验，返回解析到的地址文本。

    DNS 失败直接返回脱敏的连接错误。解析在工作线程执行，避免阻塞事件循环。
    allowlist 既支持主机名，也支持单个 IP 或 CIDR。非公网私有地址类别默认
    可用于受控连接，显式 allowlist 可额外放行运营方管理的非全球地址；硬阻断
    的特殊用途地址即使命中 allowlist 也不会放行。
    """
    validate_url_syntax(value)
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    return await validate_resolved_host(
        host,
        parsed.port or (443 if parsed.scheme == "https" else 80),
        allowlist=allowlist,
    )


def pin_resolved_url(value: str, addresses: tuple[str, ...]) -> tuple[str, str]:
    """将已校验 URL 的连接目标替换为解析 IP，同时保留原始 Host 与 TLS SNI 身份。

    仅校验 DNS 而不固定目标 IP 仍存在二次解析窗口。返回的首项用于实际 TCP 拨号，
    次项用于 HTTP ``Host`` 头（IPv6 无论是否带端口均带方括号），原始主机名用于
    TLS SNI 和证书校验。
    """
    if not addresses:
        raise DomainError("MCP_DNS_FAILED", "出站服务未返回可连接地址", 502)
    parsed = urlsplit(value)
    original_host = parsed.hostname or ""
    address = _strip_brackets(addresses[0])
    rendered = f"[{address}]" if ":" in address else address
    if parsed.port is not None:
        rendered = f"{rendered}:{parsed.port}"
    pinned = urlunsplit((parsed.scheme, rendered, parsed.path, parsed.query, parsed.fragment))
    host_header = format_host_header(original_host, parsed.port)
    return pinned, host_header


def host_without_port(value: str) -> str:
    """Extract a host from an HTTP Host header without truncating IPv6."""
    text = value.strip()
    if text.startswith("["):
        closing = text.find("]")
        if closing > 0:
            return text[1:closing]
    if text.count(":") == 1:
        return text.rsplit(":", 1)[0]
    return text


class PinnedHTTPTransport(httpx.AsyncBaseTransport):
    """HTTPX transport that rewrites validated hostnames to pinned IPs.

    The mapping is populated only after ``validate_resolved_target`` succeeds.
    Every SDK request therefore connects to a literal address and cannot trigger
    a second DNS lookup that races the SSRF decision.  The original hostname is
    retained for the Host header and TLS SNI.
    """

    def __init__(
        self,
        pins: MutableMapping[str, tuple[str, ...]],
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        origin: str | None = None,
        require_pin: bool = False,
        allowed_hosts: tuple[str, ...] = (),
    ) -> None:
        self._require_pin = require_pin
        self._origin = httpx.URL(origin) if origin else None
        self._allowed_hosts = allowed_hosts
        self._resolve_lock = asyncio.Lock()
        self.pins = pins
        self.transport = transport or httpx.AsyncHTTPTransport(trust_env=False)
        # Preserve the transport's diagnostic pool surface for existing
        # connection-limit checks without exposing a second connection pool.
        self._pool = getattr(self.transport, "_pool", None)

    async def _prepare(self, request: httpx.Request, origin: httpx.URL) -> None:
        """普通池首次发送才做 DNS 并固定全部校验通过的地址，失败时不交付传输层。

        回调在发送前已独立解析和固定 IP，必须携带原始主机身份。其余请求禁止换源。
        """
        url = request.url
        if (url.scheme, url.port) != (origin.scheme, origin.port):
            raise DomainError("INVALID_ENDPOINT", "请求协议或端口与来源不一致", 422)
        if url.host != origin.host:
            if request.extensions.get("sni_hostname") == origin.host:
                try:
                    address = ipaddress.ip_address(url.host)
                except ValueError:
                    pass
                else:
                    if _all_addresses_allowed(origin.host, (address,), self._allowed_hosts):
                        return
            raise DomainError("INVALID_ENDPOINT", "请求主机与来源不一致", 422)
        await self.prepare()

    async def prepare(self) -> None:
        """池首次交付前先固定地址，耗时的 DNS 等待之后仍由租约层复验授权。"""
        origin = self._origin
        if origin is None:
            return
        host = origin.host.lower().rstrip(".")
        if host not in self.pins:
            async with self._resolve_lock:
                if host not in self.pins:
                    self.pins[host] = await validate_resolved_target(
                        str(origin), allowlist=self._allowed_hosts
                    )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # 强制固定时连普通池的首次解析也不允许，不能在缺少凭据对应 Pin 时重新查询 DNS。
        if self._require_pin and not self.pins.get(request.url.host.lower().rstrip(".")):
            raise DomainError("SSRF_BLOCKED", "缺少已校验的固定地址", 422)
        if self._origin is not None:
            await self._prepare(request, self._origin)
        addresses = self.pins.get(request.url.host.lower().rstrip("."))
        if self._require_pin and not addresses:
            raise DomainError("SSRF_BLOCKED", "缺少已校验的固定地址", 422)
        if addresses:
            original_host = request.url.host.rstrip(".")
            pinned_url, host_header = pin_resolved_url(str(request.url), addresses)
            request.url = httpx.URL(pinned_url)
            request.headers["Host"] = host_header
            request.extensions["sni_hostname"] = original_host
        else:
            # SDK model clients may rewrite the URL to a validated literal IP
            # before handing it to HTTPX. In that path the hostname map is
            # keyed by the original name while the request still carries the
            # original Host header. Preserve that name for TLS verification.
            host_header = request.headers.get("host")
            if host_header:
                request.extensions["sni_hostname"] = host_without_port(host_header)
        return await self.transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self.transport.aclose()


def resolve_trusted_ca_file(ca_file: str | None, trusted_ca_dir: str | None) -> str | None:
    """把 CA 文件解析为位于受控根目录下的 realpath。

    未配置 CA 时返回 None。只要配置了 ca_file，就必须同时配置存在的受控目录，
    且 ca_file 必须是绝对路径和普通文件。realpath 解析后再次做目录关系判断，
    因此目录穿越和指向目录外的符号链接都会被拒绝。
    """
    if ca_file is None or not str(ca_file).strip():
        return None
    if trusted_ca_dir is None or not str(trusted_ca_dir).strip():
        raise ValueError("配置 ca_file 时必须设置 AGENT_PLATFORM_TRUSTED_CA_DIR")
    root_path = Path(trusted_ca_dir)
    if not root_path.is_absolute():
        raise ValueError("AGENT_PLATFORM_TRUSTED_CA_DIR 必须使用绝对路径")
    candidate_path = Path(ca_file)
    if not candidate_path.is_absolute():
        raise ValueError("ca_file 必须使用绝对路径")
    root = Path(os.path.realpath(root_path))
    candidate = Path(os.path.realpath(candidate_path))
    if not root.is_dir():
        raise ValueError("AGENT_PLATFORM_TRUSTED_CA_DIR 必须是存在的目录")
    try:
        candidate.relative_to(root)
    except ValueError as error:
        raise ValueError("ca_file 必须位于 AGENT_PLATFORM_TRUSTED_CA_DIR 目录内") from error
    if not candidate.is_file():
        raise ValueError("ca_file 必须是受控目录内的文件")
    return str(candidate)
