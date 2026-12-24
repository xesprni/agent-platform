"""系统用户可见名称；协议、凭据与存储标识保持兼容。"""

from enum import StrEnum
from typing import Final


class DeploymentEnvironment(StrEnum):
    """部署环境的有限集合；显示名称必须由此集合派生。"""

    TEST = "TEST"
    STAGING = "STAGING"
    PROD = "PROD"


class ProductBrand:
    """API、MCP 与身份界面共用的固定产品名称。"""

    NAME: Final = "Agent Platform"

    @classmethod
    def mfa_name(cls, environment: DeploymentEnvironment | str) -> str:
        """返回 MFA 验证器名称；环境只来自可信运行配置。"""
        try:
            normalized = (
                environment
                if isinstance(environment, DeploymentEnvironment)
                else DeploymentEnvironment(str(environment).strip().upper())
            )
        except ValueError as error:
            raise ValueError("环境必须是 TEST、STAGING 或 PROD") from error
        return f"{cls.NAME}-{normalized.value}"
