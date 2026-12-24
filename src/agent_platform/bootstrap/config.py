"""类型化运行配置；密钥由部署环境注入，不写入数据库或版本快照。"""

import json
import re
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from agent_platform.bootstrap.engine import ODBC_DRIVER, DatabaseEngine, application_url
from agent_platform.modules.agent_cli.contracts import CliDeployment
from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.identity.constants import SecurityDefaults
from agent_platform.modules.updates.contracts import validate_public_key, validate_token
from agent_platform.shared.branding import DeploymentEnvironment
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import validate_literal_host


class AgentStreamDefaults:
    """公开正文的默认合并窗口；不改变模型请求与运行预算。"""

    FLUSH_SECONDS: Final = 0.15


class LocalConsole:
    """开发管理台认可的本机地址；供来源配置和 HTTP 连接检查共用。"""

    HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})


DEFAULT_MIGRATION_STATEMENT_SECONDS: Final = 600


class MigrationOptions(BaseSettings):
    """服务与独立维护入口共用的启动策略和会话锁等待上限，单位为秒。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_", hide_input_in_errors=True)
    database_auto_migrate: bool = True
    database_statement_timeout_seconds: int = Field(default=180, ge=1, le=7200)
    database_migration_statement_timeout_seconds: int = Field(
        default=DEFAULT_MIGRATION_STATEMENT_SECONDS, ge=1, le=7200
    )
    database_migration_lock_seconds: int = Field(default=120, ge=0, le=3600)


class Settings(MigrationOptions):
    """各进程使用同一配置结构；所有时间单位为秒，连接数具有硬上限。"""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_PLATFORM_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    log_dir: Path = Path("var/logs")
    log_max_bytes: int = Field(default=20 << 20, ge=1024, le=1 << 30)
    log_backup_count: int = Field(default=10, ge=1, le=99)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    update_server_url: str = ""
    update_signing_public_key: str = ""
    update_allowed_image_prefixes: Annotated[tuple[str, ...], NoDecode] = ()
    update_test_private_ips: Annotated[tuple[str, ...], NoDecode] = ()
    update_executor_socket: Path | None = None
    update_executor_token: SecretStr | None = Field(default=None, repr=False, min_length=32)
    update_timeout_seconds: float = Field(default=10, gt=0, le=30)

    @field_validator("update_allowed_image_prefixes", "update_test_private_ips", mode="before")
    @classmethod
    def update_lists(cls, value: object) -> object:
        """环境源先保留原文，避免在归一化空配置前触发 JSON 解析。"""
        if isinstance(value, str):
            return json.loads(value) if value.strip() else ()
        return value

    @field_validator("update_server_url", "update_signing_public_key", mode="before")
    @classmethod
    def clean_update_string(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def clean_level(cls, value: object) -> object:
        return (value.strip().upper() or "INFO") if isinstance(value, str) else value

    @field_validator("log_dir", mode="before")
    @classmethod
    def clean_log_dir(cls, value: object) -> object:
        return (value.strip() or Path("var/logs")) if isinstance(value, str) else value

    @field_validator("update_executor_socket", mode="before")
    @classmethod
    def clean_executor_socket(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("update_executor_token", mode="before")
    @classmethod
    def empty_executor(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def maintenance_settings(self) -> Self:
        """私网例外只允许隔离 TEST 部署，硬阻断仍由出站策略执行。"""
        if self.update_test_private_ips and self.environment != DeploymentEnvironment.TEST:
            raise ValueError("仅测试环境可以配置更新测试地址")
        self.update_test_private_ips = tuple(
            str(ip_address(item.strip())) for item in self.update_test_private_ips
        )
        if self.update_signing_public_key:
            validate_public_key(self.update_signing_public_key)
        if self.update_executor_token:
            validate_token(self.update_executor_token.get_secret_value())
        return self

    database_engine: DatabaseEngine = DatabaseEngine.MYSQL
    database_driver: str | None = None
    state_statement_timeout_seconds: int = Field(default=30, ge=1, le=600)
    state_pool_size: int = Field(default=4, ge=1, le=32)

    @field_validator("database_driver", "database_dsn", mode="before")
    @classmethod
    def empty_database_option(cls, value: object) -> object:
        """模板留空时使用默认驱动及主地址，密码中的空格不得被裁掉。"""
        return None if isinstance(value, str) and not value.strip() else value

    database_dsn: str | None = Field(default=None, repr=False)
    database_url: str = Field(
        default="mysql+asyncmy://platform:platform@127.0.0.1:3306/platform", repr=False
    )
    environment: DeploymentEnvironment = DeploymentEnvironment.TEST
    redis_url: str = Field(default="redis://127.0.0.1:6379/0", repr=False)
    public_base_url: str | None = None

    @field_validator("public_base_url")
    @classmethod
    def public_origin(cls, value: str | None) -> str | None:
        """固定卡片公开基址，避免从未经信任的请求头推导。"""
        if not value:
            return None
        url = urlsplit(value)
        if (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.username is not None
            or "?" in value
            or "#" in value
            or url.port == 0
            or "\\" in value
        ):
            raise ValueError("公开基址须为无凭据、查询和片段的 HTTP(S) 地址")
        return value.rstrip("/")

    def validate_credentials(self) -> None:
        """各运行角色在数据库就绪前验证密钥，不在配置预览时解密业务数据。"""
        from cryptography.fernet import Fernet

        try:
            from base64 import b64decode

            key = self.credential_key.get_secret_value().encode()
            b64decode(key, altchars=b"-_", validate=True)
            Fernet(key)
        except ValueError:
            raise ValueError("credential_key 须为有效的 Fernet 密钥") from None

    bot_remote_timeout_seconds: float = Field(default=10, gt=0, le=60)
    agent_notify_timeout_seconds: float = Field(default=0.2, gt=0, le=2)
    agent_notify_connections: int = Field(default=64, ge=1, le=512)
    agent_poll_min_seconds: float = Field(default=0.3, ge=0.1, le=1)
    agent_poll_max_seconds: float = Field(default=2, ge=1, le=10)
    agent_stream_recheck_seconds: float = Field(default=15, ge=1, le=15)
    budget_timeout_seconds: float = Field(default=0.2, gt=0, le=2)
    budget_connections: int = Field(default=16, ge=1, le=128)
    secret_key: SecretStr = Field(min_length=32)
    credential_key: SecretStr
    list_cache_enabled: bool = False
    list_cache_cluster_enabled: bool = False
    list_cache_url: SecretStr | None = Field(default=None, repr=False)
    list_cache_max_connections: int = Field(default=10, ge=1, le=100)
    list_cache_timeout_seconds: float = Field(default=0.2, gt=0, le=5)
    list_cache_ttl_seconds: int = Field(default=60, ge=1, le=3600)
    list_cache_max_entry_bytes: int = Field(default=32768, ge=1024, le=1048576)
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=5, ge=0, le=100)
    access_token_seconds: int = Field(default=SecurityDefaults.ACCESS_TOKEN_SECONDS, ge=60, le=3600)
    refresh_token_seconds: int = Field(
        default=SecurityDefaults.REFRESH_TOKEN_SECONDS, ge=300, le=172800
    )
    session_absolute_seconds: int = Field(
        default=SecurityDefaults.SESSION_ABSOLUTE_SECONDS, ge=300, le=172800
    )
    reauth_seconds: int = Field(default=SecurityDefaults.REAUTH_SECONDS, ge=30, le=300)
    password_min_length: int = Field(default=SecurityDefaults.PASSWORD_MIN_LENGTH, ge=15, le=256)
    jwt_private_key_file: str | None = None
    jwt_private_key_b64: SecretStr | None = Field(default=None, repr=False)
    jwt_public_key_file: str | None = None
    jwt_verification_keys: dict[str, str] = Field(default_factory=dict, max_length=4)
    jwt_key_id: str = Field(default="console-1", min_length=1, max_length=80)
    jwt_issuer: str = "agent-platform"
    jwt_clock_skew_seconds: int = Field(default=30, ge=0, le=30)
    legacy_jwt_enabled: bool = False
    legacy_api_keys_enabled: bool = True
    local_dev_skip_mfa: bool = False
    auth_cookie_secure: bool = True
    auth_trusted_origins: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]
    auth_window_seconds: int = Field(default=300, ge=30, le=3600)
    auth_account_attempts: int = Field(default=20, ge=1, le=100)
    auth_source_attempts: int = Field(default=100, ge=1, le=1000)
    auth_hash_concurrency: int = Field(default=4, ge=1, le=16)
    auth_hash_wait_seconds: float = Field(default=1, gt=0, le=5)
    bootstrap_username: str = "admin"
    bootstrap_password: SecretStr | None = None
    web_setup_enabled: bool = False
    bootstrap_tenant_id: str = "default"
    cors_origins: list[str] = ["http://localhost:5173"]
    run_deadline_seconds: int = Field(default=120, ge=1, le=3600)
    workflow_approval_wait_seconds: int = Field(default=3600, ge=1, le=86400)
    run_lease_seconds: int = Field(default=30, ge=1, le=300)
    kafka_message_submit_max_attempts: int = Field(default=20, ge=1, le=1000)
    kafka_message_max_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    kafka_message_storage_max_bytes: int = Field(default=16777216, ge=1024, le=16777216)
    kafka_message_submit_deadline_seconds: int = Field(default=3600, ge=1, le=86400)
    run_max_attempts: int = Field(default=3, ge=1, le=20)
    schedule_transaction_attempts: int = Field(default=3, ge=1, le=5)
    schedule_retry_backoff_seconds: float = Field(default=0.025, ge=0, le=1)
    dispatch_retry_seconds: int = Field(default=15, ge=1, le=300)
    payload_max_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    policy_llm_max_concurrency: int = Field(default=8, ge=1, le=64)
    agent_cli: CliDeployment = Field(default_factory=CliDeployment)
    agent_mcp_timeout_max_seconds: int = Field(default=120, ge=1, le=120)
    openviking_url: str | None = None
    openviking_api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    openviking_trusted_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    openviking_tenant_keys: dict[str, SecretStr] = Field(default_factory=dict, repr=False, exclude=True)
    openviking_auth_mode: Literal["api_key", "trusted"] = "api_key"
    openviking_timeout_seconds: float = Field(default=30, ge=1, le=120)
    openviking_max_connections: int = Field(default=24, ge=2, le=64)
    openviking_write_concurrency: int = Field(default=6, ge=1, le=63)
    openviking_identity_ttl_seconds: float = Field(default=5, ge=0, le=10)
    openviking_response_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=8 * 1024 * 1024)

    @field_validator("openviking_url")
    @classmethod
    def knowledge_origin(cls, value: str | None) -> str | None:
        """只允许部署者指定独立服务源；明文传输限本机回环，不接受路径或内嵌认证。"""
        if not value:
            return None
        url = urlsplit(value)
        host = url.hostname
        if (not host or not re.fullmatch(r"https?://(?:[a-zA-Z0-9.-]+|\[::1\])(?::[0-9]+)?/?", value)
                or any(not label or label.startswith("-") or label.endswith("-") for label in host.split("."))
                or url.port == 0 or (url.scheme == "http" and host not in LocalConsole.HOSTS)):
            raise ValueError("OpenViking 仅接受 HTTPS 服务源或回环 HTTP 服务源")
        if host in {"metadata", "metadata.google.internal", "metadata.google", "instance-data",
                    "instance-data.ec2.internal", "metadata.azure.internal", "metadata.aws.internal",
                    "metadata.tencentyun.com", "metadata.aliyun.com", "100.100.100.200"}:
            raise ValueError("OpenViking 不允许元数据主机")
        if len(host) > 253 or any(len(label) > 63 for label in host.split(".")):
            raise ValueError("无效的 OpenViking 主机名")
        if host not in LocalConsole.HOSTS:
            try:
                validate_literal_host(host)
            except DomainError:
                raise ValueError("OpenViking 不允许特殊用途目标地址") from None
        return value.rstrip("/")

    @field_validator("openviking_api_key", "openviking_trusted_key", mode="before")
    @classmethod
    def empty_knowledge_secret(cls, value: object) -> object:
        """环境模板留空表示未配置，不裁剪凭据中的非法空白。"""
        return None if value == "" else value

    @model_validator(mode="after")
    def knowledge_credentials(self) -> Self:
        """两种身份不得混用。允许未配置以展示引导，任何已提供的凭据均须有效。"""
        direct = self.openviking_api_key
        trusted = self.openviking_trusted_key
        keys = self.openviking_tenant_keys
        if self.openviking_auth_mode == "trusted":
            if direct is not None or keys:
                raise ValueError("trusted 仅可配置独立的 OpenViking 受信凭据")
        elif trusted is not None or (direct is not None and keys):
            raise ValueError("api_key 仅可配置单一用户密钥或按租户映射的密钥")
        if any(not tenant.strip() for tenant in keys) or any(
            key is not None and not re.fullmatch(r"[!-~]{8,2048}", key.get_secret_value())
            for key in (trusted, direct, *keys.values())
        ):
            raise ValueError("OpenViking 租户不能为空，凭据须为 8 至 2048 个非空白可打印 ASCII 字符")
        return self

    grafana_mcp_url: str | None = Field(default=None)
    grafana_mcp_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    grafana_mcp_ca_file: str | None = Field(default=None)
    grafana_mcp_timeout_seconds: int = Field(default=30, ge=1, le=120)
    grafana_mcp_connect_timeout_seconds: int = Field(default=8, ge=1, le=120)
    grafana_mcp_max_concurrency: int = Field(default=8, ge=1, le=64)
    trusted_ca_dir: str | None = Field(default=None, description="受控 CA 文件根目录")
    outbound_host_allowlist: list[str] = Field(
        default_factory=list,
        max_length=100,
        description="允许额外非全球出站地址的主机名或 CIDR；私有地址类别默认允许，特殊用途始终拒绝",
    )
    # 仅约束显式有限的历史模型时限；null按运行总期限执行。
    agent_model_request_timeout_max_seconds: int = Field(default=300, ge=1, le=300)
    agent_model_retry_max_retries: int = Field(default=2, ge=0, le=2)
    agent_reply_flush_seconds: float = Field(default=AgentStreamDefaults.FLUSH_SECONDS, gt=0, le=1)
    request_body_timeout_seconds: float = Field(default=15, gt=0, le=60)
    api_docs_enabled: bool = False
    metrics_enabled: bool = True
    metrics_interval_seconds: float = Field(default=30, ge=1, le=300)
    metrics_max_series: int = Field(default=256, ge=1, le=2048)

    @field_validator("environment", mode="before")
    @classmethod
    def normalize_environment(cls, value: object) -> object:
        """环境配置允许大小写输入，内部始终使用有限的大写枚举。"""
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def local_console_origins(self) -> Self:
        """本机密码模式仅接受本机管理台的浏览器来源。"""
        if self.local_dev_skip_mfa:
            for origin in (*self.auth_trusted_origins, *self.cors_origins):
                parsed = urlsplit(origin)
                if (
                    parsed.scheme not in {"http", "https"}
                    or parsed.hostname not in LocalConsole.HOSTS
                ):
                    raise ValueError("本地免 MFA 模式要求认证及 CORS 来源全部为本机回环地址")
        return self

    @property
    def grafana_mcp_enabled(self) -> bool:
        """同时配置了端点与 Bearer 令牌时启用默认 Grafana MCP。"""
        return self.grafana_mcp_url is not None and self.grafana_mcp_token is not None

    @property
    def default_mcp_name(self) -> str | None:
        """对外只展示部署已配置的名称，不代表远端已经连通。"""
        return GrafanaMCP.NAME if self.grafana_mcp_enabled else None

    @field_validator("grafana_mcp_url", mode="before")
    @classmethod
    def validate_grafana_url(cls, value: object) -> object:
        """仅接受无凭据、无查询串的 HTTP(S) 端点，留空表示未配置。"""
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            return None
        parsed = urlsplit(normalized)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Grafana MCP 端点须为不含凭据与查询串的 HTTP(S) 地址")
        return normalized

    @field_validator("grafana_mcp_ca_file", mode="before")
    @classmethod
    def empty_grafana_mcp_ca_file(cls, value: object) -> object:
        """可选自定义 CA 路径留空时按系统默认信任链处理。"""
        if isinstance(value, str):
            normalized = value.strip()
            return normalized or None
        return value

    @field_validator("grafana_mcp_token", mode="before")
    @classmethod
    def grafana_token(cls, value: object) -> object:
        """部署只注入令牌本身，空白表示未配置，拒绝重复前缀和非法请求头。"""
        token = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(token, str):
            return value
        token = token.strip()
        if not token:
            return None
        if not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("Grafana MCP 只接受不含空格的 Bearer 令牌值")
        return token

    @field_validator("bootstrap_password", mode="before")
    @classmethod
    def empty_bootstrap_password(cls, value: object) -> object:
        """首次管理员密码留空时按未配置处理。"""
        return None if value == "" else value

    @field_validator("jwt_private_key_file", mode="before")
    @classmethod
    def empty_jwt_private_key_file(cls, value: object) -> object:
        """私钥文件路径的空白配置按未配置处理，避免与另一来源形成假冲突。"""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("jwt_private_key_b64", mode="before")
    @classmethod
    def empty_jwt_private_key_b64(cls, value: object) -> object:
        """内联私钥的空白配置按未配置处理，实际内容仍由签名服务严格解析。"""
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("trusted_ca_dir", mode="before")
    @classmethod
    def empty_trusted_ca_dir(cls, value: object) -> object:
        """受控 CA 根目录的空白配置按未配置处理。"""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def validate_database(self) -> Self:
        """DSN 是完整 SQLAlchemy 地址别名，禁止两个部署变量选择不同目标。"""
        if self.database_dsn is not None:
            if "database_url" in self.model_fields_set and self.database_dsn != self.database_url:
                raise ValueError("DATABASE_URL 与 DATABASE_DSN 不能指向不同目标")
            self.database_url = self.database_dsn
        if self.database_engine is DatabaseEngine.MYSQL and self.database_driver not in (
            None,
            "asyncmy",
        ):
            raise ValueError("MySQL 数据库驱动必须为 asyncmy")
        if self.database_engine is DatabaseEngine.SQLSERVER and self.database_driver == "asyncmy":
            raise ValueError("SQL Server 需要配置 ODBC 驱动")
        self.database_url = application_url(
            self.database_url, self.database_engine, self.database_driver or ODBC_DRIVER
        )
        return self
