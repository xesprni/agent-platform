"""显式部署安装内置技能；源码模板仅用于首次创建，MySQL 修订是运行事实源。

BuiltinSkillInstaller 在有效部署管理员的短事务中复用资产服务，稳定 UUID
隔离租户并保证重复安装不覆盖内容、启停或软删。此模块不修改 Agent 绑定，
不在应用启动或目录读取时安装；命令入口见 entrypoints.install_builtin_skills。
"""

from dataclasses import dataclass
from datetime import datetime
from importlib.resources import files
from typing import Final
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.models import AgentAsset
from agent_platform.modules.agents.schemas import CreateSkillCommand
from agent_platform.modules.agents.skill_package import SkillTextFile
from agent_platform.modules.identity.constants import (
    AuthorizationMode,
    CredentialState,
    IdentityKind,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.branding import ProductBrand
from agent_platform.shared.contracts import DomainError


class ZenJdmSkillTemplate:
    """受版本控制的首次安装材料；内容变化不改变已安装资产的稳定标识。"""

    KEY: Final = "zen-jdm-configuration"
    NAME: Final = "如何配置 ZEN 和 JDM"
    DESCRIPTION: Final = f"配置 {ProductBrand.NAME} 条件分支、分支汇合、查询短路、Kafka 输入、原生 ZEN JDM 与执行兜底，使用可验证示例完成检查、模拟和人工审核。"

    NAMESPACE: Final = UUID("c7d54ae4-b778-4fd2-a5f5-b5483ab01fd4")
    RESOURCE_PATH: Final = "builtin/zen-jdm"
    ATTACHMENTS: Final = (
        "references/platform.md",
        "references/configuration.md",
        "references/branching.md",
        "references/llm.md",
        "references/diagnostics.md",
        "references/kafka-input.md",
        "references/upgrade.md",
        "examples/table.jdm.json",
        "examples/nested.jdm.json",
        "examples/kafka-message.json",
        "examples/kafka-schema.json",
        "examples/kafka-policy.json",
        "examples/branching-policy.json",
        "examples/branching-nested-policy.json",
    )

    @classmethod
    def asset_uid(cls, tenant_id: str) -> str:
        """仅由可信租户派生，不使用可修改的显示名称或内容版本作为身份。"""
        return str(uuid5(cls.NAMESPACE, f"{tenant_id}:{cls.KEY}"))

    @classmethod
    def command(cls) -> CreateSkillCommand:
        """装配固定白名单文本资源并由公共 schema 校验，既有资产不会调用此模板更新。"""
        root = files(__package__).joinpath(cls.RESOURCE_PATH)
        attachments = [
            SkillTextFile(path=path, content=root.joinpath(path).read_text(encoding="utf-8"))
            for path in cls.ATTACHMENTS
        ]
        # 格式示例与工具 schema 同源，避免指南和编译器维护两个不同的输入格式。
        attachments.append(
            SkillTextFile(path="examples/expression.jdm.json", content=JdmContract.EXAMPLE_JSON)
        )
        content = root.joinpath("SKILL.md").read_text(encoding="utf-8")
        return CreateSkillCommand(
            name=cls.NAME,
            description=cls.DESCRIPTION,
            content=content,
            files=attachments,
        )


@dataclass(frozen=True, kw_only=True)
class BuiltinSkillInstallation:
    """安装回执仅暴露资产身份和当前状态，不输出管理员或凭据配置。"""

    asset_id: str
    revision: int
    created: bool
    enabled: bool
    deleted_at: datetime | None

    def to_json(self) -> JsonObject:
        """CLI 使用可序列化摘要；created=False 包括已停用或已软删的既有资产。"""
        return {
            "asset_id": self.asset_id,
            "revision": self.revision,
            "created": self.created,
            "enabled": self.enabled,
            "deleted_at": aware(self.deleted_at).isoformat() if self.deleted_at else None,
        }


class BuiltinSkillInstaller:
    """幂等安装当前部署租户的指南，失败事务退出后仅重读唯一键竞争的结果。"""

    MYSQL_DUPLICATE_KEY: Final = 1062

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def install(self) -> BuiltinSkillInstallation:
        """仅首次创建并审计；重复安装保留当前版本、名称、停用与软删除。

        唯一键竞争仅允许一次新事务读取，绝不重发创建或吞掉其他完整性错误。
        管理员不可用抛 BUILTIN_SKILL_ADMIN_REQUIRED；标识冲突但无本租户 Skill
        时抛 BUILTIN_SKILL_CONFLICT，既有业务事实保持不变。
        """
        try:
            return await self._install_once(allow_create=True)
        except IntegrityError as error:
            if (
                error.orig is None
                or not error.orig.args
                or error.orig.args[0] != self.MYSQL_DUPLICATE_KEY
            ):
                raise
        return await self._install_once(allow_create=False)

    async def _install_once(self, *, allow_create: bool) -> BuiltinSkillInstallation:
        """失败上下文已结束后才可进入此函数；每次重读同样复验并锁定管理员。"""
        async with self.database.sessions.begin() as session:
            actor = await self._administrator(session)
            return await self.install_for_actor(
                session, self.settings, actor, allow_create=allow_create
            )

    @classmethod
    async def install_for_actor(
        cls, session: AsyncSession, settings: Settings, actor: Actor, *, allow_create: bool = True
    ) -> BuiltinSkillInstallation:
        """在调用方持有管理员身份锁或新建管理员的事务内安装指南，提交由调用方负责。"""
        uid = ZenJdmSkillTemplate.asset_uid(actor.tenant_id)
        assets = AgentAssetService(session, settings, autocommit=False)
        existing = await cls._existing(assets, actor, uid)
        if existing is not None:
            return cls._result(existing, created=False)
        if not allow_create:
            raise DomainError("BUILTIN_SKILL_CONFLICT", "内置技能标识冲突，请核对资产状态", 409)
        await assets.create_builtin_skill(ZenJdmSkillTemplate.command(), actor, asset_uid=uid)
        asset = await assets.get(uid, AssetKinds.SKILL, actor, metadata_only=True)
        return cls._result(asset, created=True)

    async def _administrator(self, session: AsyncSession) -> Actor:
        """锁定真实部署管理员防止检查与提交之间撤权；不恢复或提升任何账号。"""
        identity = await session.scalar(
            select(Identity)
            .where(
                Identity.tenant_id == self.settings.bootstrap_tenant_id,
                Identity.username == self.settings.bootstrap_username,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            identity is None
            or not identity.enabled
            or not identity.is_admin
            or identity.kind != IdentityKind.HUMAN
            or identity.authz_mode != AuthorizationMode.SIMPLE
            or identity.credential_state != CredentialState.READY
            or not identity.password_hash
        ):
            raise DomainError(
                "BUILTIN_SKILL_ADMIN_REQUIRED", "安装需要当前部署的有效人工管理员", 403
            )
        return IdentityService.actor(identity)

    @staticmethod
    async def _existing(assets: AgentAssetService, actor: Actor, uid: str) -> AgentAsset | None:
        """受租户和 kind 限定读取，已软删资产同样命中，避免重新安装将其复活。"""
        try:
            return await assets.get(uid, AssetKinds.SKILL, actor, metadata_only=True)
        except DomainError as error:
            if error.code != "ASSET_NOT_FOUND":
                raise
            return None

    @staticmethod
    def _result(asset: AgentAsset, *, created: bool) -> BuiltinSkillInstallation:
        return BuiltinSkillInstallation(
            asset_id=asset.uid,
            revision=asset.revision,
            created=created,
            enabled=asset.enabled,
            deleted_at=asset.deleted_at,
        )
