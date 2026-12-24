"""离线核对生产启动器的 Apollo 发布读取、凭据签名和子进程契约。"""

import base64
import hmac
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from agent_platform.bootstrap.apollo import ApolloConfigError, runtime_environment
from agent_platform.entrypoints import apollo_start

STARTUP = {
    "APOLLO_ENABLED": "true",
    "APOLLO_CONFIGSERVICE": "https://apollo.invalid",
    "APOLLO_APP_ID": "platform-test",
}
URLS = {
    "AGENT_PLATFORM_DATABASE_URL": "mysql+asyncmy://tester:sample@mysql.invalid/review",
    "AGENT_PLATFORM_REDIS_URL": "redis://redis.invalid/0",
}


def release(request: httpx.Request, configurations: dict[str, str]) -> httpx.Response:
    """模拟 Config Service 已发布的 properties namespace，两个地址均为虚构测试值。"""
    app_id, cluster, namespace = request.url.path.split("/")[-3:]
    return httpx.Response(
        200,
        json={
            "appId": app_id,
            "cluster": cluster,
            "namespaceName": namespace,
            "releaseKey": "test-release",
            "configurations": configurations,
        },
    )


def test_disabled_never_fetches_configuration():
    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("禁用 Apollo 时不应发出任何请求")

    environment = {"APOLLO_ENABLED": "false", "AGENT_PLATFORM_BOOTSTRAP_TENANT_ID": "offline"}
    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        assert runtime_environment(environment, client) == environment


def test_enabled_without_endpoint_stops_before_network():
    """复用镜像时若部署漏填地址，应立即提示，不能向其他环境发送请求。"""

    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("没有指定当前环境的地址时不应发出请求")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(ApolloConfigError, match="必须设置 APOLLO_CONFIGSERVICE"):
            runtime_environment({"APOLLO_ENABLED": "true", "APOLLO_APP_ID": "platform-test"}, client)


def test_default_namespace_and_signed_request():
    access_key = "unit-test-access-secret"
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return release(request, URLS)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = runtime_environment({**STARTUP, "APOLLO_ACCESS_KEY_SECRET": access_key}, client)

    (request,) = requests
    assert request.method == "GET"
    assert str(request.url) == "https://apollo.invalid/configs/platform-test/default/application"
    timestamp = request.headers["Timestamp"]
    assert timestamp.isdigit() and len(timestamp) == 13
    signed_data = timestamp.encode() + b"\n" + request.url.raw_path
    signature = base64.b64encode(hmac.digest(access_key.encode(), signed_data, "sha1")).decode()
    assert request.headers["Authorization"] == f"Apollo platform-test:{signature}"
    assert result["AGENT_PLATFORM_DATABASE_URL"] == URLS["AGENT_PLATFORM_DATABASE_URL"]
    assert result["AGENT_PLATFORM_REDIS_URL"] == URLS["AGENT_PLATFORM_REDIS_URL"]
    assert result["AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA"] == "false"


def test_apollo_rejects_local_password_mode():
    """即使 Apollo 已发布本机免 MFA 配置，部署入口也应拒绝启动。"""
    properties = {**URLS, "AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA": "true"}
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: release(req, properties))
    ) as client:
        with pytest.raises(ApolloConfigError, match="不能启用本地免 MFA"):
            runtime_environment(STARTUP, client)


def test_process_then_first_namespace_wins_and_only_project_keys_are_loaded():
    environment = {
        **STARTUP,
        **URLS,
        "APOLLO_CLUSTER": "release",
        "APOLLO_NAMESPACES": "application,shared",
        "PATH": "/usr/bin",
    }
    releases = {
        "application": {
            "AGENT_PLATFORM_DATABASE_URL": "mysql+asyncmy://tester@other.invalid/review",
            "AGENT_PLATFORM_BOOTSTRAP_TENANT_ID": "tenant-app",
            "AGENT_PLATFORM_ENVIRONMENT": "STAGING",
            "PATH": "/unused",
            "PYTHONSTARTUP": "ignore.py",
            "ap_lower": "ignore",
        },
        "shared": {"AGENT_PLATFORM_BOOTSTRAP_TENANT_ID": "tenant-shared", "AGENT_PLATFORM_RUN_MAX_ATTEMPTS": "2"},
    }
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        assert request.method == "GET"
        assert "Authorization" not in request.headers
        return release(request, releases[request.url.path.rsplit("/", 1)[-1]])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = runtime_environment(environment, client)

    assert sorted(paths) == [
        "/configs/platform-test/release/application",
        "/configs/platform-test/release/shared",
    ]
    assert result["AGENT_PLATFORM_BOOTSTRAP_TENANT_ID"] == "tenant-app"
    assert result["AGENT_PLATFORM_ENVIRONMENT"] == "STAGING"
    assert result["AGENT_PLATFORM_RUN_MAX_ATTEMPTS"] == "2"
    assert result["AGENT_PLATFORM_DATABASE_URL"] == URLS["AGENT_PLATFORM_DATABASE_URL"]
    assert result["AGENT_PLATFORM_REDIS_URL"] == URLS["AGENT_PLATFORM_REDIS_URL"]
    assert result["PATH"] == "/usr/bin"
    assert "PYTHONSTARTUP" not in result and "ap_lower" not in result


def test_environment_properties_keep_process_override_priority():
    """MFA 环境后缀沿用 Apollo properties 的现有合并优先级。"""
    releases = {"application": {"AGENT_PLATFORM_ENVIRONMENT": "STAGING"}}

    def respond(request: httpx.Request) -> httpx.Response:
        return release(request, releases[request.url.path.rsplit("/", 1)[-1]])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        from_apollo = runtime_environment({**STARTUP, **URLS}, client)
        from_process = runtime_environment(
            {**STARTUP, **URLS, "AGENT_PLATFORM_ENVIRONMENT": "PROD"}, client
        )

    assert from_apollo["AGENT_PLATFORM_ENVIRONMENT"] == "STAGING"
    assert from_process["AGENT_PLATFORM_ENVIRONMENT"] == "PROD"


@pytest.mark.parametrize("missing", URLS)
def test_enabled_requires_explicit_database_and_broker(missing: str):
    configurations = {key: value for key, value in URLS.items() if key != missing}
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: release(req, configurations))
    ) as client:
        with pytest.raises(ApolloConfigError):
            runtime_environment(STARTUP, client)


@pytest.mark.parametrize("failure", ["http", "malformed", "transport"])
def test_failed_namespace_preserves_input_and_hides_response_and_secrets(failure: str):
    secret = "sensitive-test-canary"
    environment = {
        **STARTUP,
        "APOLLO_NAMESPACES": "application,unavailable",
        "APOLLO_ACCESS_KEY_SECRET": secret,
    }
    original = dict(environment)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/application"):
            return release(request, {**URLS, "AGENT_PLATFORM_SECRET_KEY": secret})
        if failure == "http":
            return httpx.Response(403, text=secret)
        if failure == "malformed":
            return httpx.Response(200, json={"configurations": secret})
        raise httpx.ConnectError(secret, request=request)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ApolloConfigError) as caught:
            runtime_environment(environment, client)
    assert environment == original
    assert secret not in str(caught.value)


def test_startup_forwards_argument_boundaries_and_exit_status(tmp_path):
    """作用域限定在临时目录和独立环境，避免继承开发机配置或读取本机 dotenv。"""
    arguments = ["with spaces", "", "--flag=$literal"]
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_platform.entrypoints.apollo_start",
            sys.executable,
            "-c",
            "import json,sys; print(json.dumps(sys.argv[1:])); sys.exit(17)",
            *arguments,
        ],
        cwd=tmp_path,
        env={
            "APOLLO_ENABLED": "false",
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        },
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 17
    assert json.loads(completed.stdout) == arguments


def test_schema_command_receives_apollo_database_url_before_execution(monkeypatch):
    """在真正连接数据库前截住 exec，验证建表工具会收到显式进程环境。"""
    command = [
        "python",
        "-m",
        "agent_platform.bootstrap.schema",
        "check",
        "--url-env",
        "AGENT_PLATFORM_DATABASE_URL",
    ]
    client = httpx.Client(transport=httpx.MockTransport(lambda request: release(request, URLS)))
    monkeypatch.setattr(apollo_start.httpx, "Client", lambda: client)
    monkeypatch.setattr(apollo_start.os, "environ", dict(STARTUP))
    monkeypatch.setattr(sys, "argv", ["apollo-start", *command])

    def inspect_exec(file: str, args: list[str], environment: dict[str, str]) -> None:
        assert file == command[0] and args == command
        assert environment["AGENT_PLATFORM_DATABASE_URL"] == URLS["AGENT_PLATFORM_DATABASE_URL"]
        assert environment["AGENT_PLATFORM_REDIS_URL"] == URLS["AGENT_PLATFORM_REDIS_URL"]
        raise SystemExit(0)

    monkeypatch.setattr(apollo_start.os, "execvpe", inspect_exec)
    with pytest.raises(SystemExit) as captured:
        apollo_start.main()
    assert captured.value.code == 0
