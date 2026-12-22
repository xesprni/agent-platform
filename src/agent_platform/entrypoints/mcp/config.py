"""对外 MCP 配置；缺省关闭，启动时明确校验公开资源地址与允许策略。"""

from pydantic import AnyHttpUrl, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MCPSettings(BaseSettings):
    """独立 AGENT_PLATFORM_MCP_ 环境变量；None 策略范围表示调用身份的整个租户。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_MCP_", env_file=".env", extra="ignore")
    enabled: bool = False
    public_url: AnyHttpUrl | None = None
    allowed_policy_ids: list[str] | None = Field(default=None, max_length=1000)
    request_max_bytes: int = Field(default=1_048_576, ge=1024, le=4_194_304)

    @model_validator(mode="after")
    def validate_enabled(self) -> "MCPSettings":
        """显式启用必须声明含 /mcp 的对外地址；用于资源元数据和 DNS 重绑定保护。"""
        if self.enabled and (self.public_url is None or self.public_url.path != "/mcp"):
            raise ValueError("启用 MCP 必须设置路径为 /mcp 的 AGENT_PLATFORM_MCP_PUBLIC_URL")
        return self
