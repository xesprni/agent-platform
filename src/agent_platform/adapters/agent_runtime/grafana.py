"""默认 Grafana MCP 的专用连接与按需发现。传输复用 MCPRemoteClient，模型不接触凭据。"""

import asyncio
import ssl
import sys
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Final
from weakref import ReferenceType, ref

import httpx
from jsonschema.exceptions import ValidationError as JSONSchemaValidationError
from pydantic import ValidationError

from agent_platform.adapters.agent_runtime.mcp import MCPDeadline, MCPQuerySession, MCPRemoteClient
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.grafana_mcp import (
    DiscoveredMCPTool,
    GrafanaConnectionInfo,
    GrafanaDirectoryQuery,
    GrafanaMCP,
    GrafanaToolCall,
    MCPDiscoveryResult,
)
from agent_platform.modules.agents.prompt_contract import PromptContractService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError, InputRejectedError, SnapshotStore
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject


def grafana_tls_context(ca_file: str | Path | None = None) -> ssl.SSLContext:
    """默认使用系统信任链；配置可选自定义 CA 时仅对该客户端生效，保留证书链及主机名验证。"""
    if ca_file:
        return ssl.create_default_context(cafile=str(ca_file))
    return ssl.create_default_context()


class GrafanaMCPClient:
    """每个 Runtime 持有独立连接池。未配置凭据不建池，未使用工具不请求内网。"""

    DIRECTORY_TTL_SECONDS: Final = 15.0
    DIRECTORY_CAPACITY: Final = 32
    DIRECTORY_KEY: Final = GrafanaMCP.SNAPSHOT_KEY + ":schemas"
    # 每个 Streamable HTTP 会话可能同时占用事件流和请求连接。
    CONNECTIONS_PER_SESSION: Final = 2
    # 兼容文本形式的分页参数时，在解析前限制位数，防止对超长数字做大整数转换。
    MAX_LIMIT_DIGITS: Final = len(str(sys.maxsize))

    def __init__(self, settings: Settings) -> None:
        # 按运行快照对象身份隔离，不强引用运行。缓存只服务目录展示，不授予调用权限。
        self._directories: OrderedDict[
            int, tuple[ReferenceType[SnapshotStore], float, dict[str, JsonObject]]
        ] = OrderedDict()
        self.timeout = min(
            settings.grafana_mcp_timeout_seconds, settings.agent_mcp_timeout_max_seconds
        )
        self.max_bytes = settings.payload_max_bytes
        self.slots = asyncio.Semaphore(settings.grafana_mcp_max_concurrency)
        self.url: str | None = settings.grafana_mcp_url
        self.http: httpx.AsyncClient | None = None
        if settings.grafana_mcp_enabled and settings.grafana_mcp_token is not None:
            self.http = httpx.AsyncClient(
                headers={
                    "Authorization": f"Bearer {settings.grafana_mcp_token.get_secret_value()}"
                },
                verify=grafana_tls_context(settings.grafana_mcp_ca_file),
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(
                    self.timeout,
                    connect=min(self.timeout, settings.grafana_mcp_connect_timeout_seconds),
                ),
                limits=httpx.Limits(
                    max_connections=settings.grafana_mcp_max_concurrency
                    * self.CONNECTIONS_PER_SESSION
                ),
            )

    def snapshot(self) -> JsonObject:
        """返回当前部署配置的固定端点快照；未配置时拒绝。"""
        if self.url is None:
            raise DomainError("MCP_NOT_CONFIGURED", "未配置默认 Grafana MCP", 404)
        return GrafanaMCP.snapshot(self.url)

    async def close(self) -> None:
        """宿主排空运行后关闭进程 HTTP 池。"""
        if self.http is not None:
            await self.http.aclose()

    def describe(self) -> GrafanaConnectionInfo:
        """只读部署契约，打开管理页不会连接远端。"""
        if self.http is None or self.url is None:
            raise DomainError("MCP_NOT_CONFIGURED", "未配置默认 Grafana MCP", 404)
        return GrafanaConnectionInfo(
            name=GrafanaMCP.NAME,
            url=self.url,
            transport=GrafanaMCP.TRANSPORT,
            authentication="Bearer",
            timeout_seconds=self.timeout,
            tools=list(GrafanaMCP.CATALOG),
        )

    @asynccontextmanager
    async def _query_session(
        self, deadline: MCPDeadline, authorize: Callable[[], Awaitable[Actor]] | None = None
    ) -> AsyncIterator[MCPQuerySession]:
        """管理探测和执行共用 HTTP 池、并发和截止时间。执行在排队后复验运行身份。"""
        if self.http is None or self.url is None:
            raise DomainError("MCP_NOT_CONFIGURED", "未配置默认 Grafana MCP", 404)
        client = MCPRemoteClient(
            GrafanaMCP.snapshot(self.url),
            {},
            deadline=deadline,
            http_client=self.http,
            # Grafana 是部署固定端点，且 HTTP 池已由 Runtime 独立装配，
            # 用户不能通过配置改变此地址。
            allow_private_network=True,
        )
        try:
            async with asyncio.timeout(deadline.remaining()), self.slots:
                if authorize is not None:
                    (await authorize()).require(Permission.DATA_READ)
                async with client.query_session() as session:
                    yield session
        except TimeoutError as error:
            raise DomainError("MCP_TIMEOUT", "Grafana MCP 超过调用总期限", 504) from error

    async def discover(self) -> MCPDiscoveryResult:
        """实际握手并列出运行可用的查询工具，不执行任何工具或修改运行快照。"""
        started = monotonic()
        async with self._query_session(MCPDeadline.after(self.timeout)) as session:
            available = self._eligible(session.tools)
        result = MCPDiscoveryResult(
            checked_at=datetime.now(UTC),
            duration_ms=round((monotonic() - started) * 1000),
            tools=list(available.values()),
        )
        check_size(result.model_dump(mode="json"), self.max_bytes)
        return result

    async def available(self, snapshots: SnapshotStore) -> bool:
        """只向接受时已授权的运行提供固定目录，历史运行不会因部署新增令牌而扩权。"""
        return (
            self.http is not None
            and self.url is not None
            and await snapshots.get(GrafanaMCP.SNAPSHOT_KEY) == GrafanaMCP.snapshot(self.url)
        )

    @staticmethod
    def parse(name: str, payload: JsonObject) -> GrafanaDirectoryQuery | GrafanaToolCall:
        """只接受固定入口和查询工具，禁止将模型参数当作连接配置或授权来源。"""
        try:
            command: GrafanaDirectoryQuery | GrafanaToolCall
            if name == GrafanaMCP.LIST:
                command = GrafanaDirectoryQuery.model_validate(payload)
            elif name == GrafanaMCP.CALL:
                command = GrafanaToolCall.model_validate(payload)
            else:
                raise DomainError("MCP_TOOL_DENIED", "未开放该 Grafana 入口", 403)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="Grafana MCP 工具参数无效") from None
        if command.tool_name is not None and command.tool_name not in GrafanaMCP.READ_TOOLS:
            raise InputRejectedError("MCP_TOOL_DENIED", "Grafana 仅开放指定查询工具", 403)
        return command

    async def execute(
        self,
        command: GrafanaDirectoryQuery | GrafanaToolCall,
        snapshots: SnapshotStore,
        authorize: Callable[[], Awaitable[Actor]],
        *,
        reserve: Callable[[], Awaitable[JsonObject | None]] | None = None,
    ) -> JsonObject:
        """共享调用总期限，含排队、发现和发送。策略已预留步骤，Agent 校验后再预留回执。"""
        if self.http is None or not await self.available(snapshots):
            raise DomainError("MCP_TOOL_DENIED", "本次运行未授权默认 Grafana MCP", 403)
        InputValidation.check_size(command.model_dump(mode="json"), self.max_bytes)
        deadline = MCPDeadline.after(self.timeout)
        if isinstance(command, GrafanaDirectoryQuery):
            entry = self._directories.get(id(snapshots))
            if entry and entry[0]() is snapshots and monotonic() < entry[1]:
                async with asyncio.timeout(deadline.remaining()):
                    (await authorize()).require(Permission.DATA_READ)
                    tool = entry[2].get(command.tool_name) if command.tool_name else None
                    if command.tool_name and tool is None:
                        raise DomainError("MCP_CATALOG_CHANGED", "Grafana 查询工具不可用或已变更", 409)
                    if reserve is not None:
                        cached = await reserve()
                        if cached is not None:
                            return cached
                    return deepcopy(tool) if tool is not None else {"tools": [*sorted(entry[2])]}
        async with self._query_session(deadline, authorize) as session:
            directory = await self._directory(session.tools, snapshots)
            try:
                reference = ref(snapshots)
            except TypeError:
                # 不支持弱引用的快照实现只走实时目录。
                pass
            else:
                self._directories[id(snapshots)] = (
                    reference, monotonic() + self.DIRECTORY_TTL_SECONDS, deepcopy(directory)
                )
                self._directories.move_to_end(id(snapshots))
                while len(self._directories) > self.DIRECTORY_CAPACITY:
                    self._directories.popitem(last=False)
            tool = directory.get(command.tool_name) if command.tool_name else None
            if command.tool_name and tool is None:
                raise DomainError("MCP_CATALOG_CHANGED", "Grafana 查询工具不可用或已变更", 409)
            if isinstance(command, GrafanaToolCall):
                arguments = self._validated_arguments(tool, command.arguments)
            (await authorize()).require(Permission.DATA_READ)
            if reserve is not None:
                cached = await reserve()
                if cached is not None:
                    return cached
            if isinstance(command, GrafanaDirectoryQuery):
                return tool if tool is not None else {"tools": [*sorted(directory)]}
            deadline.remaining()
            result = await session.call(command.tool_name, arguments)
            (await authorize()).require(Permission.DATA_READ)
            check_size(result, self.max_bytes)
            return result

    @staticmethod
    def _eligible(discovered: list[JsonObject]) -> dict[str, DiscoveredMCPTool]:
        """平台许可与远端能力取交集，禁止自行声明的写入与破坏性操作。"""
        tools: dict[str, DiscoveredMCPTool] = {}
        for item in discovered:
            name = str(item["name"])
            annotations = item.get("annotations")
            if isinstance(annotations, dict) and (
                annotations.get("destructiveHint") is True
                or annotations.get("readOnlyHint") is False
            ):
                continue
            if name in GrafanaMCP.READ_TOOLS:
                tools[name] = DiscoveredMCPTool(
                    name=name,
                    description=str(item.get("description") or ""),
                    inputSchema=JSON_OBJECT_ADAPTER.validate_python(item["inputSchema"]),
                )
        return tools

    @classmethod
    async def _directory(
        cls, discovered: list[JsonObject], snapshots: SnapshotStore
    ) -> dict[str, JsonObject]:
        """首次发现固定各查询参数摘要。远端说明仅展示给人，不进入模型或改变历史摘要。"""
        tools: dict[str, JsonObject] = {
            name: {"name": name, "inputSchema": tool.inputSchema}
            for name, tool in cls._eligible(discovered).items()
        }
        fingerprints = {name: digest(tool) for name, tool in tools.items()}
        fixed = await snapshots.get(cls.DIRECTORY_KEY)
        if fixed is None:
            await snapshots.put(cls.DIRECTORY_KEY, fingerprints)
            return tools
        return {name: tool for name, tool in tools.items() if fixed.get(name) == fingerprints[name]}

    @classmethod
    def _validated_arguments(cls, tool: JsonObject | None, arguments: JsonObject) -> JsonObject:
        """保持原始确认参数和回执摘要不变，仅返回通过当前工具 Schema 校验的发送值。"""
        if tool is None:
            raise DomainError("MCP_TOOL_DENIED", "Grafana 工具未授权", 403)
        schema = JSON_OBJECT_ADAPTER.validate_python(tool["inputSchema"])
        if tool.get("name") == GrafanaMCP.SEARCH_DASHBOARDS:
            arguments = cls._dashboard_arguments(schema, arguments)
        try:
            PromptContractService.validate_value(schema, arguments, "INVALID_TOOL_ARGUMENTS")
        except DomainError as error:
            if not isinstance(error.__cause__, JSONSchemaValidationError):
                raise
            raise InputRejectedError(
                error.code,
                "Grafana 参数不符合工具结构，尚未调用查询",
                correction="请先获取该工具的参数结构，根据必填项和字段类型修正后再调用。",
            ) from None
        return arguments

    @classmethod
    def _dashboard_arguments(cls, schema: JsonObject, arguments: JsonObject) -> JsonObject:
        """部分模型把看板条数生成为字符串。仅在远端要求整数时转换规范的正十进制文本。

        不补缺省值，不改变数量、查询表达式或标识符。歧义输入交给原始校验器拒绝。
        """
        limit = arguments.get("limit")
        if not isinstance(limit, str) or not 0 < len(limit) <= cls.MAX_LIMIT_DIGITS:
            return arguments
        if not limit.isascii() or not limit.isdecimal() or limit.startswith("0"):
            return arguments
        properties = schema.get("properties")
        spec = properties.get("limit") if isinstance(properties, dict) else None
        if not isinstance(spec, dict) or spec.get("type") != "integer":
            return arguments
        return {**arguments, "limit": int(limit)}
