"""应用装配安全边界：认证Cookie的来源限制和依赖失败的脱敏响应。"""

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError, OperationalError

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings


def configured_app() -> FastAPI:
    """只建立ASGI路由，不启动数据库或运行时生命周期。"""
    return create_app(
        Settings(
            _env_file=None,
            secret_key="isolated-assembly-test-secret-key",
            credential_key="unused-without-lifespan",
            cors_origins=["https://console.example"],
        )
    )


async def test_cookie_cors_requires_exact_origin_and_csrf_header() -> None:
    """明确来源可携带Cookie和CSRF头，跨站来源不能取得许可。"""
    app = configured_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://api.example"
    ) as client:
        for origin, allowed in [
            ("https://console.example", True),
            ("https://other.example", False),
        ]:
            response = await client.options(
                "/admin/platform/auth/refresh",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "X-CSRF-Token,Content-Type",
                },
            )
            assert (response.status_code == 200) is allowed
            assert (response.headers.get("access-control-allow-origin") == origin) is allowed
            if allowed:
                assert response.headers["access-control-allow-credentials"] == "true"


def test_wildcard_origin_cannot_enable_cookie_authentication() -> None:
    """配置错误在装配期明确失败，避免认证Cookie使用通配来源。"""
    with pytest.raises(ValueError, match="明确列出可信"):
        create_app(
            Settings(
                _env_file=None,
                secret_key="isolated-assembly-test-secret-key",
                credential_key="unused-without-lifespan",
                cors_origins=["*"],
            )
        )


@pytest.mark.parametrize("field", ["auth_trusted_origins", "cors_origins"])
def test_local_password_configuration_requires_loopback_origins(field: str) -> None:
    """启用本地密码模式时，公开的来源配置应在启动阶段被拒绝。"""
    with pytest.raises(ValueError, match="本机回环地址"):
        Settings(
            _env_file=None,
            secret_key="isolated-assembly-test-secret-key",
            credential_key="unused-without-lifespan",
            local_dev_skip_mfa=True,
            **{field: ["https://console.example"]},
        )


@pytest.mark.parametrize(
    ("server", "client_ip", "status"),
    [
        ("127.0.0.1", "127.0.0.1", 200),
        ("127.0.0.1", "192.0.2.10", 403),
        ("192.0.2.11", "127.0.0.1", 403),
    ],
)
async def test_local_console_checks_both_socket_addresses(
    server: str, client_ip: str, status: int
) -> None:
    """客户端自报本机 Host 和转发来源也不能将外部连接变为本机开发请求。"""
    app = create_app(
        Settings(
            _env_file=None,
            secret_key="isolated-assembly-test-secret-key",
            credential_key="unused-without-lifespan",
            local_dev_skip_mfa=True,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(client_ip, 10000)),
        base_url=f"http://{server}",
    ) as client:
        response = await client.get(
            "/health/live", headers={"Host": "localhost", "X-Forwarded-For": "127.0.0.1"}
        )
    assert response.status_code == status
    if status == 403:
        assert response.json()["error"]["code"] == "LOCAL_CONSOLE_ONLY"


@pytest.mark.parametrize("conflict", [False, True])
async def test_database_errors_are_sanitized_without_losing_conflict_status(conflict: bool) -> None:
    """数据库错误不可返回SQL/参数；唯一冲突仍保留409而非泛化成503。"""
    app = configured_app()

    @app.get("/assembly-error")
    async def database_error() -> None:
        error_type = IntegrityError if conflict else OperationalError
        raise error_type(
            "private statement", {"secret": "private-value"}, RuntimeError("driver-secret")
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://api.example"
    ) as client:
        response = await client.get("/assembly-error")
    assert response.status_code == (409 if conflict else 503)
    assert response.json()["error"]["code"] == (
        "RESOURCE_CONFLICT" if conflict else "DEPENDENCY_UNAVAILABLE"
    )
    assert response.json()["trace_id"] == response.headers["x-trace-id"]
    assert "private" not in response.text and "driver-secret" not in response.text


def test_simplified_management_only_exposes_direct_openapi_credentials() -> None:
    """取消角色、OAuth及旧前缀，不能只在导航中隐藏仍可调用的入口。"""
    schema = configured_app().openapi()
    paths = schema["paths"]
    assert {path for path in paths if path.startswith("/rpc-api/platform/")} == {
        "/rpc-api/platform/policies/{policy_id}/evaluations",
        "/rpc-api/platform/evaluations",
        "/rpc-api/platform/evaluations/{run_id}",
        "/rpc-api/platform/workflow-triggers/{uid}/invoke",
        "/rpc-api/platform/a2a/bots/{bot_uid}",
        "/rpc-api/platform/a2a/bots/{bot_uid}/agent.json",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}",
        "/rpc-api/platform/a2a/bots/{bot_uid}/tasks/{task_id}/cancel",
    }
    assert not any(path.startswith(("/v1/roles", "/v1/permissions", "/open/v1")) for path in paths)
    assert "/oauth/token" not in paths
    assert "/admin/platform/accounts/{account_id}/roles" not in paths
    assert not any(
        path.endswith(("/grants", "/budgets", "/rotate"))
        for path in paths
        if path.startswith("/admin/platform/applications")
    )
    schemes = schema["components"]["securitySchemes"]
    assert "ApplicationBasic" not in schemes
    assert schemes["ApplicationBearer"]["bearerFormat"] == "Application credential"


@pytest.mark.parametrize(
    "path", ["/v1/roles", "/v1/permissions", "/oauth/token", "/open/v1/evaluations"]
)
async def test_removed_authorization_entrypoints_are_not_mounted(path: str) -> None:
    """已取消入口在启动数据库之前就不存在，不保留另一套鉴权兼容旁路。"""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=configured_app()), base_url="https://api.example"
    ) as client:
        response = await client.request("POST" if path == "/oauth/token" else "GET", path)
    assert response.status_code == 404
