"""默认连接的管理接口。真实 SDK 向内存中的 HTTP 替身握手，禁止意外发送业务请求。"""

import json
import socket
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import SecretStr

from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient
from agent_platform.adapters.agent_runtime.mcp_errors import connection_failure
from agent_platform.api.dependencies import get_actor, get_session
from agent_platform.api.mcp_connections.router import mcps, router
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError

PATH = "/admin/riskcenter/mcp-connections/default"


def client() -> GrafanaMCPClient:
    """独立连接池，令牌只用于离线认证校验。"""
    return GrafanaMCPClient(
        Settings(
            secret_key=SecretStr("s" * 32),
            credential_key=SecretStr("synthetic"),
            grafana_mcp_url="https://grafana.example.invalid/mcp",
            grafana_mcp_token=SecretStr("synthetic-monitor-token"),
        )
    )


async def test_management_discovery_uses_runtime_filter_and_never_executes_tools() -> None:
    grafana = client()
    session = AsyncMock()
    actor = Actor(
        id="local",
        tenant_id="unit",
        internal_id=1,
        username="test",
        permissions=frozenset({Permission.READ}),
    )
    app = FastAPI()
    app.include_router(router)
    app.state.runtime = SimpleNamespace(grafana_mcp=grafana)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_actor] = lambda: actor
    methods: list[str] = []

    def remote(request: httpx.Request) -> httpx.Response:
        session.rollback.assert_awaited_once()
        body = json.loads(request.content)
        method = body["method"]
        methods.append(method)
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": body["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "unit", "version": "1"},
            }
        else:
            assert method == "tools/list"
            result = {
                "tools": [
                    {
                        "name": "search_dashboards",
                        "description": "搜索",
                        "inputSchema": {"type": "object"},
                    },
                    {
                        "name": "query_prometheus",
                        "inputSchema": {"type": "object"},
                        "annotations": {"readOnlyHint": False},
                    },
                    {"name": "update_dashboard", "inputSchema": {"type": "object"}},
                ]
            }
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    await grafana.close()
    grafana.http = httpx.AsyncClient(transport=httpx.MockTransport(remote))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as api:
            detail = await api.get(PATH)
            assert detail.status_code == 200
            assert detail.json()["name"] == GrafanaMCP.NAME
            assert {item["name"] for item in detail.json()["tools"]} == GrafanaMCP.READ_TOOLS
            assert "synthetic-monitor-token" not in detail.text
            with pytest.raises(DomainError, match="权限"):
                await api.post(PATH + "/test")
            assert not methods
            actor = actor.model_copy(update={"permissions": frozenset(Permission)})
            response = await api.post(PATH + "/test")
            assert response.status_code == 200
            assert response.json()["tools"] == [
                {
                    "name": "search_dashboards",
                    "description": "搜索",
                    "inputSchema": {"type": "object"},
                }
            ]
            assert response.json()["duration_ms"] >= 0
            assert "synthetic-monitor-token" not in response.text
            assert methods == ["initialize", "notifications/initialized", "tools/list"]
    finally:
        await grafana.close()


async def test_management_listing_keeps_configured_default_name_without_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP 资产分页与部署级默认连接并列返回，列表不携带令牌或远端配置。"""
    actor = Actor(
        id="local",
        tenant_id="unit",
        internal_id=1,
        username="test",
        permissions=frozenset({Permission.READ}),
    )
    listing = {"items": [], "total": 0}
    monkeypatch.setattr(AgentAssetService, "list", AsyncMock(return_value=listing))
    result = await mcps(
        AsyncMock(),
        Settings(
            secret_key=SecretStr("s" * 32),
            credential_key=SecretStr(Fernet.generate_key().decode()),
            grafana_mcp_url="https://grafana.example.invalid/mcp",
            grafana_mcp_token=SecretStr("synthetic-monitor-token"),
        ),
        actor,
    )
    assert result == {"items": [], "total": 0, "default_mcp": GrafanaMCP.NAME}
    assert "synthetic-monitor-token" not in str(result)


async def test_management_listing_marks_unconfigured_default_as_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未配置部署令牌时列表明确返回空默认项，不能回落到租户资产。"""
    actor = Actor(
        id="local",
        tenant_id="unit",
        internal_id=1,
        username="test",
        permissions=frozenset({Permission.READ}),
    )
    listing = {"items": [], "total": 0}
    monkeypatch.setattr(AgentAssetService, "list", AsyncMock(return_value=listing))
    result = await mcps(
        AsyncMock(),
        Settings(
            secret_key=SecretStr("s" * 32),
            credential_key=SecretStr(Fernet.generate_key().decode()),
            grafana_mcp_token=SecretStr("  "),
        ),
        actor,
    )
    assert result == {"items": [], "total": 0, "default_mcp": None}


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx.ConnectTimeout("private"), "MCP_CONNECT_TIMEOUT"),
        (socket.gaierror("private"), "MCP_DNS_FAILED"),
        (ConnectionRefusedError("private"), "MCP_CONNECTION_REFUSED"),
        (ssl.SSLCertVerificationError("private"), "MCP_TLS_FAILED"),
        (httpx.ReadTimeout("private"), "MCP_TIMEOUT"),
        (
            httpx.HTTPStatusError(
                "private",
                request=httpx.Request("POST", "https://unit.invalid"),
                response=httpx.Response(401),
            ),
            "MCP_AUTH_FAILED",
        ),
    ],
)
def test_nested_transport_failure_is_classified_without_secrets(
    error: Exception, code: str
) -> None:
    classified = connection_failure(ExceptionGroup("sdk", [error]), "MCP 初始化")
    assert classified.code == code
    assert "private" not in classified.message


async def test_failed_handshake_reports_network_stage_without_retry() -> None:
    grafana = client()
    attempts = 0

    def unavailable(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectTimeout("private")

    await grafana.close()
    grafana.http = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
    try:
        with pytest.raises(DomainError) as result:
            await grafana.discover()
        assert result.value.code == "MCP_CONNECT_TIMEOUT" and "初始化" in result.value.message
        assert attempts == 1
    finally:
        await grafana.close()
