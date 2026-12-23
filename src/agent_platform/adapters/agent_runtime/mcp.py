"""真实 MCP 握手与调用；v4 使用跨发现/调用的单一截止时间和有界目录。"""
import asyncio
import codecs
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import Final
from urllib.parse import urljoin, urlsplit

import httpx
from httpx_sse import SSEError
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from pydantic import TypeAdapter

from agent_platform.adapters.agent_runtime.mcp_errors import connection_failure
from agent_platform.modules.agents.prompt_contract import PromptContractService
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, check_size, digest
from agent_platform.shared.network import pin_resolved_url, validate_resolved_target
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, STRING_LIST_ADAPTER


def _secure_mcp_http_client_factory(
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    auth: httpx.Auth | None = None,
) -> httpx.AsyncClient:
    """为 SDK 创建禁用代理环境变量和重定向的短生命周期 HTTP 客户端。"""
    return httpx.AsyncClient(
        headers=headers,
        timeout=timeout,
        auth=auth,
        trust_env=False,
        follow_redirects=False,
    )


def _url_origin(url: httpx.URL) -> tuple[str, str, int]:
    """提取规范化的 (scheme, host, port) 同源三元组，用于 MCP 出站来源校验。"""
    scheme = url.scheme.lower()
    host = url.host.strip().lower().rstrip(".")
    port = url.port or (443 if scheme == "https" else 80)
    return scheme, host, port


class _MCPOriginSSEError(SSEError):
    """在 SSE 响应流阶段即刻中止跨源 endpoint，避免 mcp SDK 0 缓冲通道死锁。"""

    def __init__(self, domain_error: DomainError) -> None:
        super().__init__(domain_error.message)
        self.domain_error = domain_error


def _validate_sse_endpoint(
    base_url: str,
    endpoint_data: str,
    expected_origin: tuple[str, str, int],
) -> None:
    """校验 SSE endpoint 事件解析后的绝对目标必须严格与初始端点同源且无凭据。"""
    resolved = urljoin(base_url, endpoint_data.strip())
    try:
        target = httpx.URL(resolved)
    except httpx.InvalidURL as error:
        raise _MCPOriginSSEError(
            DomainError("SSRF_BLOCKED", "MCP SSE 端点地址无效", 422)
        ) from error
    if (
        target.scheme.lower() not in {"http", "https"}
        or not target.host
        or target.username
        or target.password
        or _url_origin(target) != expected_origin
    ):
        raise _MCPOriginSSEError(
            DomainError("SSRF_BLOCKED", "MCP SSE 端点超出已登记同源范围", 422)
        )


_SSE_NEWLINE_RE: Final = re.compile(r"\r|\n")


class _SSEOriginGuardStream(httpx.AsyncByteStream):
    """流式检查 SSE `endpoint` 事件，拒绝任何跨源或非法协议相对地址。"""

    MAX_LINE_CHARS: Final = 16 * 1024
    MAX_ENDPOINT_DATA_CHARS: Final = 16 * 1024

    def __init__(
        self,
        stream: httpx.AsyncByteStream,
        *,
        base_url: str,
        expected_origin: tuple[str, str, int],
    ) -> None:
        self._stream = stream
        self._base_url = base_url
        self._expected_origin = expected_origin

    async def __aiter__(self) -> AsyncIterator[bytes]:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending_cr = False
        line_parts: list[str] = []
        line_len = 0
        line_truncated = False
        event_name = ""
        data_lines: list[str] = []
        data_chars = 0
        data_overflow = False

        def dispatch_endpoint() -> None:
            if event_name != "endpoint":
                return
            if data_overflow:
                raise _MCPOriginSSEError(
                    DomainError(
                        "SSRF_BLOCKED",
                        "MCP SSE endpoint exceeded maximum allowed length",
                        422,
                    )
                )
            if data_lines:
                _validate_sse_endpoint(
                    self._base_url, "\n".join(data_lines), self._expected_origin
                )

        def process_line(line: str, truncated: bool) -> None:
            nonlocal event_name, data_lines, data_chars, data_overflow
            if line == "" and not truncated:
                dispatch_endpoint()
                event_name = ""
                data_lines = []
                data_chars = 0
                data_overflow = False
                return
            if line.startswith(":"):
                return
            if ":" in line:
                field, value = line.split(":", 1)
                if value.startswith(" "):
                    value = value[1:]
                if field == "event":
                    event_name = "" if truncated else value
                elif field == "data":
                    if truncated:
                        data_overflow = True
                    elif not data_overflow:
                        added = len(value) + (1 if data_lines else 0)
                        if data_chars + added > self.MAX_ENDPOINT_DATA_CHARS:
                            data_overflow = True
                        else:
                            data_lines.append(value)
                            data_chars += added
            elif not truncated:
                if line == "event":
                    event_name = ""
                elif line == "data" and not data_overflow:
                    added = 1 if data_lines else 0
                    if data_chars + added > self.MAX_ENDPOINT_DATA_CHARS:
                        data_overflow = True
                    else:
                        data_lines.append("")
                        data_chars += added

        def append_segment(segment: str) -> None:
            nonlocal line_len, line_truncated
            if line_truncated or not segment:
                return
            remaining = self.MAX_LINE_CHARS - line_len
            if remaining > 0:
                piece = segment[:remaining]
                line_parts.append(piece)
                line_len += len(piece)
            if len(segment) > remaining:
                line_truncated = True

        def feed_text(text: str) -> None:
            nonlocal pending_cr, line_len, line_truncated
            if not text:
                return
            pos = 0
            length = len(text)
            if pending_cr:
                pending_cr = False
                if text[0] == "\n":
                    pos = 1
            while pos < length:
                match = _SSE_NEWLINE_RE.search(text, pos)
                if match is None:
                    append_segment(text[pos:])
                    break
                end = match.start()
                if end > pos:
                    append_segment(text[pos:end])
                line = "".join(line_parts)
                line_parts.clear()
                line_len = 0
                truncated = line_truncated
                line_truncated = False
                process_line(line, truncated)
                delim = text[end]
                pos = end + 1
                if delim == "\r":
                    if pos < length:
                        if text[pos] == "\n":
                            pos += 1
                    else:
                        pending_cr = True

        async for chunk in self._stream:
            feed_text(decoder.decode(chunk, final=False))
            yield chunk
        feed_text(decoder.decode(b"", final=True))
        if line_parts or line_truncated:
            line = "".join(line_parts)
            line_parts.clear()
            line_len = 0
            truncated = line_truncated
            line_truncated = False
            process_line(line, truncated)
        dispatch_endpoint()

    async def aclose(self) -> None:
        await self._stream.aclose()


class _PinnedHTTPTransport(httpx.AsyncBaseTransport):
    """强制 MCP 请求停留在已登记同源、固定已校验 IP 并阻断 HTTP 重定向。"""

    def __init__(
        self,
        server_hostname: str,
        addresses: tuple[str, ...] = (),
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        expected_origin: tuple[str, str, int] | None = None,
    ) -> None:
        self.server_hostname = server_hostname
        self.addresses = addresses
        self.expected_origin = expected_origin
        # SDK 可能独立构造内部传输层；此处同样禁用代理环境变量，防止
        # HTTP_PROXY/HTTPS_PROXY 将已校验 MCP 请求转发到未校验地址。
        self.transport = transport or httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.username or request.url.password:
            raise DomainError("SSRF_BLOCKED", "MCP 请求目标不能包含认证信息", 422)
        logical_url = str(request.url)
        if self.expected_origin is not None:
            if _url_origin(request.url) != self.expected_origin:
                raise DomainError("SSRF_BLOCKED", "MCP 请求目标超出已登记同源范围", 422)
        else:
            normalized_expected = self.server_hostname.strip().lower().rstrip(".")
            if normalized_expected and request.url.host.strip().lower().rstrip(".") != normalized_expected:
                raise DomainError("SSRF_BLOCKED", "MCP 请求主机超出已登记范围", 422)
        if self.addresses:
            # MCP SDK 收到原始同源 URL 以执行协议层校验；此处在真正发送前
            # 改写 TCP 拨号目标为已校验 IP，同时保留原始 Host 与 TLS SNI。
            pinned_url, host_header = pin_resolved_url(logical_url, self.addresses)
            request.url = httpx.URL(pinned_url)
            request.headers["Host"] = host_header
        request.extensions["sni_hostname"] = self.server_hostname
        response = await self.transport.handle_async_request(request)
        # mcp SDK 的 stream_within_origin 会忽略 follow_redirects=False 并自行跟随
        # 3xx（含 http->https 升级）。在传输层统一拦截 3xx 重定向，防止凭据外泄或
        # 跳转到未校验端口/协议。
        if 300 <= response.status_code < 400 and "location" in response.headers:
            await response.aclose()
            raise DomainError("SSRF_BLOCKED", "MCP 不允许跟随 HTTP 重定向", 422)
        content_type = response.headers.get("content-type", "").lower()
        if (
            self.expected_origin is not None
            and "text/event-stream" in content_type
            and isinstance(response.stream, httpx.AsyncByteStream)
        ):
            response = httpx.Response(
                status_code=response.status_code,
                headers=response.headers,
                stream=_SSEOriginGuardStream(
                    response.stream,
                    base_url=logical_url,
                    expected_origin=self.expected_origin,
                ),
                extensions=response.extensions,
                request=response.request,
            )
        return response

    async def aclose(self) -> None:
        await self.transport.aclose()


class MCPRequestLimits:
    """目录按整个响应计量，不能截取前缀后假装发现完整。"""

    LEGACY_TIMEOUT_SECONDS: Final = 30
    MAX_PAGES: Final = 10
    MAX_TOOLS: Final = 100
    MAX_DISCOVERY_TOOLS: Final = 256
    MAX_DIRECTORY_BYTES: Final = 1048576
    MAX_DESCRIPTION_BYTES: Final = 16000
    MAX_RESULT_BYTES: Final = 1048576


@dataclass(frozen=True, kw_only=True)
class MCPDeadline:
    """进程内单调时间截止点；构造者已取绑定、部署、活动和运行期限的最小值。"""

    expires_at: float

    @classmethod
    def after(cls, seconds: float) -> "MCPDeadline":
        return cls(expires_at=monotonic() + max(0, seconds))

    def remaining(self) -> float:
        remaining = self.expires_at - monotonic()
        if remaining <= 0:
            raise DomainError("MCP_TIMEOUT", "MCP 操作总期限已耗尽", 504)
        return remaining


async def _call_tool(client: ClientSession, name: str, arguments: JsonObject) -> JsonObject:
    """调用方已核对授权，统一处理远端错误和结果体积。"""
    result = await client.call_tool(name, arguments)
    if result.isError:
        raise DomainError("MCP_TOOL_FAILED", "远程 MCP 工具返回错误", 502)
    payload = result.model_dump(mode="json")
    check_size(payload, MCPRequestLimits.MAX_RESULT_BYTES)
    return payload


@dataclass(frozen=True, kw_only=True)
class MCPQuerySession:
    """一次发现和一次查询共用同一握手及 SDK Schema 缓存，仅在会话内有效。"""

    tools: list[JsonObject]
    _client: ClientSession

    async def call(self, name: str, arguments: JsonObject) -> JsonObject:
        """拒绝调用授权交集之外的工具，不跟随远端临时新增的能力。"""
        if not any(tool["name"] == name for tool in self.tools):
            raise DomainError("MCP_TOOL_DENIED", "MCP 工具未授权", 403)
        return await _call_tool(self._client, name, arguments)


class MCPRemoteClient:
    """一次调用拥有一个有界协议会话，不把服务端指令当成平台授权。"""

    def __init__(
        self,
        config: JsonObject,
        credential: JsonObject,
        *,
        deadline: MCPDeadline | None = None,
        http_client: httpx.AsyncClient | None = None,
        allowed_hosts: tuple[str, ...] | list[str] = (),
        allow_private_network: bool = False,
    ) -> None:
        self.config, self.deadline = config, deadline
        self.http_client = http_client
        self.allowed_hosts = tuple(allowed_hosts)
        self.allow_private_network = allow_private_network
        if self.http_client is not None:
            # Runtime 注入的客户端也必须保持 MCP 的出站边界，避免调用方
            # 后续把默认 follow_redirects/trust_env 打开后绕过此适配器。
            self.http_client.follow_redirects = False
            self.http_client._trust_env = False
        self.headers = {"Authorization": f"Bearer {credential['bearer_token']}"} if credential.get("bearer_token") else {}

    @staticmethod
    def wire_name(connection_id: str, name: str) -> str:
        """按连接与远端原名生成稳定标识，不让远端名字覆盖平台内置能力。"""
        return f"mcp_{digest({'connection': connection_id, 'name': name})[:40]}"

    @staticmethod
    def _domain_error(error: BaseException) -> DomainError | None:
        """SDK 流退出会嵌套单成员异常组，保留其中平台校验的受控错误。

        多个独立失败不能任意选取一个代表整体，仍交由调用方返回脱敏协议错误。
        不展开取消类 BaseException，不改变取消传播与流关闭语义。
        """
        while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if isinstance(error, _MCPOriginSSEError):
            return error.domain_error
        return error if isinstance(error, DomainError) else None

    @asynccontextmanager
    async def session(self, *, managed: bool = False) -> AsyncGenerator[ClientSession, None]:
        """单次调用使用原始总期限。仅运行内的会话所有者可在握手后接管超时与关闭。"""
        url = str(self.config["url"])
        try:
            parsed_url = httpx.URL(url)
            parsed_split = urlsplit(url)
            _ = parsed_split.port
            expected_origin = _url_origin(parsed_url)
            original_hostname = parsed_split.hostname or ""
        except (httpx.InvalidURL, ValueError) as error:
            raise DomainError("INVALID_ENDPOINT", "MCP 连接地址或端口无效", 422) from error
        remaining = self.deadline.remaining() if self.deadline else MCPRequestLimits.LEGACY_TIMEOUT_SECONDS
        async with asyncio.timeout(remaining) as budget:
            addresses: tuple[str, ...] = ()
            if not self.allow_private_network:
                addresses = await validate_resolved_target(url, allowlist=self.allowed_hosts)
            if self.config["transport"] == "sse":
                def client_factory(
                    headers: dict[str, str] | None = None,
                    timeout: httpx.Timeout | None = None,
                    auth: httpx.Auth | None = None,
                ) -> httpx.AsyncClient:
                    merged_headers = {**self.headers, **(headers or {})}
                    return httpx.AsyncClient(
                        headers=merged_headers,
                        timeout=timeout,
                        auth=auth,
                        transport=_PinnedHTTPTransport(
                            original_hostname,
                            addresses,
                            expected_origin=expected_origin,
                        ),
                        trust_env=False,
                        follow_redirects=False,
                    )
                async with sse_client(
                    url,
                    headers=self.headers,
                    timeout=min(5, remaining),
                    sse_read_timeout=remaining,
                    httpx_client_factory=client_factory,
                ) as streams:
                    async with ClientSession(streams[0], streams[1], read_timeout_seconds=timedelta(seconds=min(20, remaining))) as client:
                        await client.initialize()
                        if managed:
                            # 运行持有会话，各操作由借用方独立约束，空闲期间不占用操作预算。
                            budget.reschedule(None)
                        yield client
            else:
                # 每次会话新建固定传输层客户端，避免 SDK 绕过 SSRF 校验再次解析 DNS。
                # 私网测试注入显式客户端时保持原有调用路径。
                if self.allow_private_network and self.http_client is not None:
                    transport = streamable_http_client(url, http_client=self.http_client)
                    client_to_close: httpx.AsyncClient | None = None
                else:
                    client_to_close = httpx.AsyncClient(
                        headers={**self.headers},
                        timeout=remaining,
                        transport=_PinnedHTTPTransport(
                            original_hostname,
                            addresses,
                            expected_origin=expected_origin,
                        ),
                        trust_env=False,
                        follow_redirects=False,
                    )
                    transport = streamable_http_client(url, http_client=client_to_close)
                try:
                    async with transport as streams:
                        async with ClientSession(streams[0], streams[1], read_timeout_seconds=timedelta(seconds=remaining)) as client:
                            await client.initialize()
                            if managed:
                                # 运行持有会话，各操作由借用方独立约束，空闲期间不占用操作预算。
                                budget.reschedule(None)
                            yield client
                finally:
                    if client_to_close is not None:
                        await client_to_close.aclose()

    @asynccontextmanager
    async def query_session(self) -> AsyncGenerator[MCPQuerySession, None]:
        """部署级查询只取跨版本可用交集，避免重新握手后再向 SDK 获取一次完整目录。"""
        allowed = TypeAdapter(frozenset[str]).validate_python(self.config["allowed_tools"])
        phase = "MCP 初始化"
        try:
            async with self.session() as client:
                phase = "MCP 工具发现"
                tools = await self._bounded_directory(client, allowed, require_all=False)
                phase = "MCP 查询会话"
                yield MCPQuerySession(tools=tools, _client=client)
        except DomainError:
            raise
        except TimeoutError as error:
            raise DomainError("MCP_TIMEOUT", "MCP 查询超过总期限", 504) from error
        except Exception as error:
            controlled = self._domain_error(error)
            if controlled is not None:
                raise controlled from error
            raise connection_failure(error, phase) from error

    async def list_tools(self) -> JsonObject:
        """v4 验证所有页的规模、重复名称、Schema 与分页游标；旧协议保持最近100项语义。"""
        allowed = STRING_LIST_ADAPTER.validate_python(self.config["allowed_tools"])
        try:
            async with self.session() as client:
                if self.deadline is None:
                    result = await client.list_tools()
                    tools = [tool.model_dump(mode="json") for tool in result.tools if tool.name in allowed][:100]
                else:
                    tools = await self._bounded_directory(client, frozenset(allowed))
                return JSON_OBJECT_ADAPTER.validate_python({"status": "SUCCEEDED", "tools": tools})
        except DomainError:
            raise
        except TimeoutError as error:
            raise DomainError("MCP_TIMEOUT", "MCP 能力发现超过总期限", 504) from error
        except Exception as error:
            controlled = self._domain_error(error)
            if controlled is not None:
                raise controlled from error
            raise DomainError("MCP_CONNECTION_FAILED", "MCP 握手或能力发现失败", 502) from error

    @staticmethod
    async def _bounded_directory(
        client: ClientSession, allowed: frozenset[str], *, require_all: bool = True
    ) -> list[JsonObject]:
        # 默认目录可能包含大量不授权的管理工具。只消费允许项，仍按完整分页计量。
        maximum = (
            MCPRequestLimits.MAX_TOOLS if require_all else MCPRequestLimits.MAX_DISCOVERY_TOOLS
        )
        tools: list[JsonObject] = []
        names: set[str] = set()
        cursors: set[str] = set()
        cursor = None
        size = 0
        for _ in range(MCPRequestLimits.MAX_PAGES):
            result = await client.list_tools(cursor=cursor)
            size += len(canonical_json(result.model_dump(mode="json")).encode())
            if size > MCPRequestLimits.MAX_DIRECTORY_BYTES:
                raise DomainError("MCP_CATALOG_LIMIT", "MCP 目录体积超过限制", 502)
            for tool in result.tools:
                if tool.name in names or len(names) >= maximum:
                    raise DomainError("MCP_CATALOG_LIMIT", "MCP 目录工具重复或数量超过限制", 502)
                names.add(tool.name)
                if not require_all and tool.name not in allowed:
                    continue
                if len((tool.description or "").encode()) > MCPRequestLimits.MAX_DESCRIPTION_BYTES:
                    raise DomainError("MCP_CATALOG_LIMIT", "MCP 工具说明超过限制", 502)
                PromptContractService.schema(JSON_OBJECT_ADAPTER.validate_python(tool.inputSchema))
                if tool.name in allowed:
                    tools.append(JSON_OBJECT_ADAPTER.validate_python(tool.model_dump(mode="json")))
            cursor = result.nextCursor
            if cursor is None:
                if require_all and not allowed.issubset(names):
                    raise DomainError("MCP_CATALOG_CHANGED", "登记的 MCP 工具未出现在完整目录中", 409)
                return tools
            if cursor in cursors:
                raise DomainError("MCP_CATALOG_LIMIT", "MCP 分页游标重复", 502)
            cursors.add(cursor)
        raise DomainError("MCP_CATALOG_LIMIT", "MCP 目录页数超过限制", 502)

    async def call(self, name: str, arguments: JsonObject) -> JsonObject:
        """未知/未授权工具发送前拒绝；发送后异常由回执层保留未知结果，绝不重试。"""
        allowed = STRING_LIST_ADAPTER.validate_python(self.config["allowed_tools"])
        if name not in allowed:
            raise DomainError("MCP_TOOL_DENIED", "MCP 工具未授权", 403)
        try:
            async with self.session() as client:
                return await _call_tool(client, name, arguments)
        except DomainError:
            raise
        except TimeoutError as error:
            raise DomainError("MCP_TIMEOUT", "MCP 工具调用超过总期限", 504) from error
        except Exception as error:
            controlled = self._domain_error(error)
            if controlled is not None:
                raise controlled from error
            raise DomainError("MCP_TOOL_FAILED", "远程 MCP 工具调用失败", 502) from error
