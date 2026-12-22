"""验证普通产品名称固定，MFA 名称只由运行配置环境派生。"""

from urllib.parse import unquote, urlparse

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
        (DeploymentEnvironment.TEST, "AGENT-PLATFORM-TEST"),
        ("staging", "AGENT-PLATFORM-STAGING"),
        ("PROD", "AGENT-PLATFORM-PROD"),
    ],
)
def test_mfa_brand_suffix_maps_each_deployment_environment(
    environment: DeploymentEnvironment | str, expected: str
) -> None:
    """MFA 验证器名称使用固定产品名和规范化环境后缀。"""
    assert ProductBrand.NAME == "AGENT-PLATFORM"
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
    assert unquote(urlparse(uri).path.removeprefix("/")) == ("AGENT-PLATFORM-PROD:operator")
    assert "issuer=AGENT-PLATFORM-PROD" in uri


def test_api_and_builtin_skill_keep_fixed_product_brand() -> None:
    """API 文档标题和首次安装指南不随部署环境改变。"""
    settings = Settings(
        _env_file=None,
        secret_key="isolated-branding-test-secret-key",
        credential_key=Fernet.generate_key().decode(),
        environment=DeploymentEnvironment.STAGING,
    )
    assert create_app(settings).title == "AGENT-PLATFORM"
    command = ZenJdmSkillTemplate.command()
    assert "AGENT-PLATFORM" in command.description
    assert "Legacy Risk Center" not in command.description
    assert "AGENT-PLATFORM" in command.content
    assert "Legacy Risk Center" not in command.content
