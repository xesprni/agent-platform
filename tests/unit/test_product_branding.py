"""验证普通产品名称固定，MFA 名称只由运行配置环境派生。"""

from urllib.parse import parse_qs, unquote, urlparse

import pytest
from cryptography.fernet import Fernet

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.builtin_skills import ZenJdmSkillTemplate
from agent_platform.modules.identity.otp import OtpProvider
from agent_platform.shared.branding import DeploymentEnvironment, ProductBrand


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        (DeploymentEnvironment.TEST, "Agent Platform-TEST"),
        ("staging", "Agent Platform-STAGING"),
        ("PROD", "Agent Platform-PROD"),
    ],
)
def test_mfa_brand_suffix_maps_each_deployment_environment(
    environment: DeploymentEnvironment | str, expected: str
) -> None:
    """MFA 验证器名称使用固定产品名和规范化环境后缀。"""
    assert ProductBrand.NAME == "Agent Platform"
    assert ProductBrand.mfa_name(environment) == expected


def test_settings_reads_environment_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """运行配置从 AGENT_PLATFORM_ENVIRONMENT 读取环境，未配置时默认测试环境。"""
    monkeypatch.setenv("AGENT_PLATFORM_ENVIRONMENT", "staging")
    settings = Settings(
        _env_file=None,
        secret_key="isolated-branding-test-secret-key",
        credential_key="isolated-branding-credential-key",
    )
    assert settings.environment is DeploymentEnvironment.STAGING


def test_mfa_provisioning_uri_uses_environment_brand_as_issuer() -> None:
    """验证器 URI 的 issuer 和账户标签都使用运行配置中的环境后缀。"""
    settings = Settings(
        _env_file=None,
        secret_key="isolated-branding-test-secret-key",
        credential_key=Fernet.generate_key().decode(),
        environment=DeploymentEnvironment.PROD,
    )
    _, _, uri = OtpProvider(settings).enroll("operator")
    assert unquote(urlparse(uri).path.removeprefix("/")) == ("Agent Platform-PROD:operator")
    assert parse_qs(urlparse(uri).query)["issuer"] == ["Agent Platform-PROD"]


def test_api_and_builtin_skill_keep_fixed_product_brand() -> None:
    """API 文档标题和首次安装指南不随部署环境改变。"""
    settings = Settings(
        _env_file=None,
        secret_key="isolated-branding-test-secret-key",
        credential_key=Fernet.generate_key().decode(),
        environment=DeploymentEnvironment.STAGING,
    )
    assert create_app(settings).title == "Agent Platform"
    command = ZenJdmSkillTemplate.command()
    assert "Agent Platform" in command.description
    assert "Legacy Risk Center" not in command.description
    assert "Agent Platform" in command.content
    assert "Legacy Risk Center" not in command.content


@pytest.mark.parametrize("size", [63, 64, 65, 1024])
def test_audit_resource_boundary(size: int) -> None:
    """业务标识和拒绝路径都必须适合两种应用库的索引列。"""
    from starlette.requests import Request

    from agent_platform.modules.audit.http_rejection import _rejection_resource
    from agent_platform.modules.audit.models import AuditRecord

    value = "/" + "界" * (size - 1)
    resource = AuditRecord(resource_id=value).resource_id
    request = Request({"type": "http"})
    assert len(resource) == min(size, 64)
    assert _rejection_resource(request, value) == value[:64]
    if size <= 64:
        assert resource == value
    else:
        assert resource != AuditRecord(resource_id=value + "a").resource_id


def test_platform_openapi_routes_only() -> None:
    """只保留通用决策入口，外部执行仍在独立应用认证域。"""
    settings = Settings(
        _env_file=None, secret_key="a" * 32, credential_key=Fernet.generate_key().decode()
    )
    schema = create_app(settings).openapi()
    paths = schema["paths"]
    assert "/admin/platform/evaluations/{run_id}/trace" in paths
    assert "/rpc-api/platform/evaluations" in paths
    assert all(
        path.startswith(("/admin/platform/", "/rpc-api/platform/", "/health/")) for path in paths
    )
    assert all("/risk/" not in path for path in paths)


def test_audit_supplementary_unicode_fits_sqlserver() -> None:
    """64 个码元的临界值、中间代理对和超限标识。"""
    from starlette.requests import Request

    from agent_platform.modules.audit.http_rejection import _rejection_resource
    from agent_platform.modules.audit.models import AuditRecord

    exact = "𠮷" * 32
    assert AuditRecord(resource_id=exact).resource_id == exact
    assert len(AuditRecord(resource_id=exact + "a").resource_id.encode("utf-16-le")) == 128
    assert _rejection_resource(Request({"type": "http"}), "/" + exact) == "/" + "𠮷" * 31
