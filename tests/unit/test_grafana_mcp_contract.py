"""默认 Grafana MCP 的证书、部署凭据、授权和目录边界。全部验证均不访问内网。"""

import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pydantic import SecretStr, ValidationError

from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient, grafana_tls_context
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.grafana_mcp import GrafanaDirectoryQuery, GrafanaMCP
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JsonObject

TEST_GRAFANA_URL = "https://grafana.example.invalid/mcp"


def settings(token: str, *, url: str | None = TEST_GRAFANA_URL) -> Settings:
    """独立合成配置，不依赖真实密钥。"""
    return Settings(
        secret_key=SecretStr("s" * 32),
        credential_key=SecretStr("synthetic"),
        grafana_mcp_url=url,
        grafana_mcp_token=SecretStr(token),
    )


def test_tls_context_enforces_hostname_and_supports_optional_custom_ca(tmp_path: Path) -> None:
    default_ctx = grafana_tls_context()
    assert default_ctx.check_hostname and default_ctx.verify_mode == ssl.CERT_REQUIRED

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "unit-test-ca")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(days=1))
        .not_valid_after(datetime.now(UTC) + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    ca_path = tmp_path / "test-ca.crt"
    ca_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    custom_ctx = grafana_tls_context(ca_path)
    assert custom_ctx.check_hostname and custom_ctx.verify_mode == ssl.CERT_REQUIRED
    [root] = custom_ctx.get_ca_certs(binary_form=True)
    assert root == cert.public_bytes(serialization.Encoding.DER)


def test_token_is_server_only_and_blank_does_not_enable_tools() -> None:
    assert settings("  ").default_mcp_name is None
    assert settings("private-test-token", url=None).default_mcp_name is None
    assert settings("private-test-token", url="  ").default_mcp_name is None
    for invalid in ("Bearer test-key", "secret\r\nX-Forged: header"):
        with pytest.raises(ValidationError):
            settings(invalid)
    for bad_url in ("ftp://grafana.example/mcp", "https://user:pass@grafana.example/mcp"):
        with pytest.raises(ValidationError):
            settings("private-test-token", url=bad_url)
    config = settings("private-test-token")
    assert config.default_mcp_name == GrafanaMCP.NAME
    assert "grafana_mcp_token" not in config.model_dump()
    assert "private-test-token" not in repr((config, GrafanaMCP.snapshot(TEST_GRAFANA_URL)))
    for name in GrafanaMCP.DESCRIPTIONS:
        schema = GrafanaMCP.schema(name)
        assert "private-test-token" not in str(schema) and TEST_GRAFANA_URL not in str(schema)


@pytest.mark.parametrize("tool", ["update_dashboard", "grafana_api_request", "new_read_tool"])
def test_query_does_not_inherit_write_or_unknown_capabilities(tool: str) -> None:
    with pytest.raises(InputRejectedError) as failure:
        GrafanaMCPClient.parse(GrafanaMCP.CALL, {"tool_name": tool, "arguments": {}})
    assert failure.value.code == "MCP_TOOL_DENIED"


@pytest.mark.parametrize("field", ["url", "headers", "bearer_token", "tenant_id"])
def test_model_cannot_override_connection_or_identity(field: str) -> None:
    with pytest.raises(InputRejectedError):
        GrafanaMCPClient.parse(GrafanaMCP.LIST, {field: "override"})


def test_dashboard_limit_is_normalized_only_for_an_explicit_integer() -> None:
    """真实模型输出过带引号的条数。仅兼容该字段，不改确认参数或放宽上限。"""
    integer: JsonObject = {"type": "integer", "maximum": 2}
    schema: JsonObject = {"type": "object", "properties": {"limit": integer}}
    tool: JsonObject = {"name": "search_dashboards", "inputSchema": schema}
    arguments: JsonObject = {"query": "01", "limit": "1"}
    validate = GrafanaMCPClient._validated_arguments
    assert validate(tool, arguments) == {"query": "01", "limit": 1}
    assert arguments["limit"] == "1"
    for value in ("01", " 1", "１", "1.0", "0", "-1", "3", "9" * 5000):
        with pytest.raises(InputRejectedError):
            validate(tool, {"limit": value})
    with pytest.raises(InputRejectedError):
        validate({**tool, "name": "query_loki_logs"}, arguments)
    text_schema: JsonObject = {"properties": {"limit": {"type": "string"}}}
    assert validate({**tool, "inputSchema": text_schema}, arguments) == arguments


async def test_legacy_or_retargeted_snapshot_and_revoked_actor_never_send() -> None:
    client = GrafanaMCPClient(settings("synthetic-token"))
    actor = Actor(
        id="a",
        internal_id=1,
        username="user",
        tenant_id="t",
        permissions=frozenset({Permission.EXECUTE}),
    )
    snapshots = AsyncMock()
    authorize = AsyncMock(return_value=actor)
    try:
        for previous in (
            None,
            {**GrafanaMCP.snapshot(TEST_GRAFANA_URL), "url": "https://other.invalid/mcp"},
        ):
            snapshots.get.return_value = previous
            assert not await client.available(snapshots)
            with pytest.raises(DomainError) as denied:
                await client.execute(GrafanaDirectoryQuery(), snapshots, authorize)
            assert denied.value.code == "MCP_TOOL_DENIED"
        authorize.assert_not_awaited()
        snapshots.get.return_value = GrafanaMCP.snapshot(TEST_GRAFANA_URL)
        with pytest.raises(DomainError) as revoked:
            await client.execute(GrafanaDirectoryQuery(), snapshots, authorize)
        assert revoked.value.code == "FORBIDDEN"
    finally:
        await client.close()
    assert client.http is not None and client.http.is_closed
