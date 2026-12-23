"""管理台首次配置用例。部署显式放行后，首个完成设置的用户创建管理员；安装状态以 MySQL 为准。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.sdk_schema import SdkSchemaService
from agent_platform.modules.agents.builtin_skills import BuiltinSkillInstaller
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.constants import AccountAuditAction, SecurityDefaults
from agent_platform.modules.identity.initial_admin import InitialAdministrator
from agent_platform.modules.identity.passwords import PasswordAuthenticator
from agent_platform.modules.identity.service import IdentityService
from agent_platform.shared.contracts import DomainError


class ConsoleSetupStatus(BaseModel):
    """required 表示等待网页创建，pending 表示等待运维配置，complete 包含历史安装。"""

    state: Literal["required", "pending", "complete"]
    password_min_length: int


class ConfigureAdministrator(BaseModel):
    """用户选择首次管理员的账号和密码；租户及权限由服务端决定。"""

    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=120, pattern=r"^[^\s]+$")
    password: SecretStr = Field(min_length=1, max_length=SecurityDefaults.PASSWORD_MAX_LENGTH)


class ConsoleSetup:
    """提交时重新争用租户唯一键，使多个 Pod 或浏览器并发时最多一份创建事务生效。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings
        self.sdk_schema = SdkSchemaService(
            database.engine, statement_timeout=settings.database_migration_statement_timeout_seconds
        )

    async def status(self) -> ConsoleSetupStatus:
        """仅显式开放且未设无人值守密码时允许网页创建；已有安装始终保持关闭。"""
        async with self.database.sessions() as session:
            installed = await InitialAdministrator(
                session, self.settings.bootstrap_tenant_id
            ).installed()
        state: Literal["required", "pending", "complete"]
        if installed:
            state = "complete"
        elif self.settings.web_setup_enabled and self.settings.bootstrap_password is None:
            state = "required"
        else:
            state = "pending"
        return ConsoleSetupStatus(
            state=state, password_min_length=self.settings.password_min_length
        )

    async def configure(self, command: ConfigureAdministrator) -> None:
        """窗口开放且密码有效时准备 SDK 状态表，再原子提交管理员、策略、指南和审计。

        SDK DDL 独立于账号事务。SDK 失败时首次设置仍可重试；若账号事务失败，
        重试将复用已完成的 SDK 初始化。已有账号的部署由管理员单独初始化组件。
        """
        status = await self.status()
        if status.state == "complete":
            raise InitialAdministrator.already_installed()
        if status.state != "required":
            raise DomainError("SETUP_UNAVAILABLE", "当前部署未开放网页初始化", 409)
        digest = await PasswordAuthenticator(self.settings).hash(
            command.password.get_secret_value()
        )
        await self.sdk_schema.initialize()
        async with self.database.sessions.begin() as session:
            identity = await InitialAdministrator(
                session, self.settings.bootstrap_tenant_id
            ).create(command.username, digest)
            actor = IdentityService.actor(identity)
            await BuiltinSkillInstaller.install_for_actor(session, self.settings, actor)
            record_audit(
                session,
                actor,
                AuditEvent(
                    action=AccountAuditAction.CREATED,
                    resource_id=actor.id,
                    payload={"source": "console_setup", "is_admin": True},
                ),
            )
