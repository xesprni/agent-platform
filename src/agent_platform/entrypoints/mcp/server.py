"""真正的 FastMCP Streamable HTTP 入口，可独立运行或由宿主装配。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Mount

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.file_logging import role_logging
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.mcp.auth import PlatformTokenVerifier
from agent_platform.entrypoints.mcp.config import MCPSettings
from agent_platform.entrypoints.mcp.tools import MCPRuleTools
from agent_platform.modules.diagnostics.logs import LogRole
from agent_platform.modules.identity.schemas import Permission
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.branding import ProductBrand
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder, ProcessRole


class RuleMCPServer:
    """只拥有 MCP 会话管理器；数据库与连接池由创建它的宿主负责关闭。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        config: MCPSettings,
        runner: PolicyRunner,
        *,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        if not config.enabled or config.public_url is None:
            raise DomainError("MCP_DISABLED", "MCP 可选入口未启用", 503)
        url = config.public_url
        host = url.host or "localhost"
        authority = f"{host}:{url.port}" if url.port else host
        origin = f"{url.scheme}://{authority}"
        allowed_hosts, allowed_origins = [authority], [origin]
        # URL 类型会补齐默认端口，但浏览器 Host/Origin 通常省略它。
        if (url.scheme, url.port) in {("http", 80), ("https", 443)}:
            allowed_hosts.append(host)
            allowed_origins.append(f"{url.scheme}://{host}")
        self.server = FastMCP(
            f"{ProductBrand.NAME} 规则工具",
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            max_request_body_size=config.request_max_bytes,
            token_verifier=PlatformTokenVerifier(database, settings),
            auth=AuthSettings(
                issuer_url=url,
                resource_server_url=url,
                required_scopes=[Permission.READ],
                validate_token_resource=False,
            ),
            transport_security=TransportSecuritySettings(
                allowed_hosts=allowed_hosts, allowed_origins=allowed_origins
            ),
        )
        self.tools = MCPRuleTools(database, settings, config, runner, metrics=metrics)
        self.tools.register(self.server)
        self.app = self.server.streamable_http_app()

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None, None]:
        """ASGI Mount 不会自动启动子 lifespan，宿主必须显式进入此上下文一次。"""
        async with self.server.session_manager.run():
            yield


def create_app() -> Starlette:
    """独立 uvicorn 工厂；默认关闭时启动失败，绝不暴露未认证的备用工具入口。"""
    settings, config = Settings(), MCPSettings()
    if not config.enabled:
        raise DomainError("MCP_DISABLED", "MCP 可选入口未启用", 503)
    database = Database(settings)
    runtime = Runtime(database, settings, role=ProcessRole.MCP)
    endpoint = RuleMCPServer(
        database, settings, config, runtime.policy_runner, metrics=runtime.metrics
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None, None]:
        runtime.start_metrics()
        async with role_logging(settings, LogRole.MCP):
            try:
                await database.prepare()
                async with endpoint.lifespan():
                    yield
            finally:
                await runtime.close()
                await database.close()

    return Starlette(routes=[Mount("/", app=endpoint.app)], lifespan=lifespan)
