"""运行时资产访问：身份和连接启停即时生效，不信任模型提供的身份。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agent_cli.contracts import CliBinding
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.model_catalog import ModelCatalog
from agent_platform.modules.agents.models import AgentAsset
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import (
    JSON_OBJECT_ADAPTER,
    JSON_OBJECT_LIST_ADAPTER,
    STRING_LIST_ADAPTER,
)


class RuntimeAssetAccess:
    """只返回后端使用的凭据；调用前完成短事务，网络 I/O 不占业务锁。"""

    def __init__(self, database: Database, settings: Settings, claim: RunClaim) -> None:
        self.database, self.settings, self.claim = database, settings, claim

    async def authorize(self) -> Actor:
        """调用前后复验 Profile 与 Skill 访问，返回实时权限与接受时权限的交集。"""
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, self.claim)
            await RunService.assert_fenced(session, self.claim)
            actor = await AgentProfileAccess.require_run(session, self.claim, database=self.database)
            await self._require_skills(session, actor)
            return actor

    async def _require_skills(self, session: AsyncSession, actor: Actor) -> None:
        """固定Skill删除即时撤权，本地工具与凭据调用均不绕过，不改旧快照。"""
        skill_ids = {str(item["id"]) for item in self.claim.bundle.get("skills", [])}
        if not skill_ids:
            return
        active = set(await session.scalars(select(AgentAsset.uid).where(
            AgentAsset.uid.in_([parse_public_uid(value) for value in skill_ids]), AgentAsset.tenant_id == actor.tenant_id,
            AgentAsset.kind == "skill", AgentAsset.enabled.is_(True), AgentAsset.deleted_at.is_(None))))
        if active != skill_ids:
            raise DomainError("ASSET_DISABLED", "运行绑定的Skill已停用或删除", 403)

    async def credential(self, asset_id: str, kind: str, *, capability: str | None = None) -> JsonObject:
        """身份现权限与接受请求时权限取交集，撤权不等待 token 过期。"""
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, self.claim)
            await RunService.assert_fenced(session, self.claim)
            actor = await AgentProfileAccess.require_run(session, self.claim, database=self.database)
            await self._require_skills(session, actor)
            assets = AgentAssetService(session, self.settings)
            asset = await assets.get(asset_id, AssetKinds.AGENT_MODELS if kind == AssetKinds.MODEL else kind, actor)
            current = await assets.revision(asset)
            frozen = JSON_OBJECT_ADAPTER.validate_python(self.claim.bundle["model"]) if kind == "model" else next(
                (item for item in JSON_OBJECT_LIST_ADAPTER.validate_python(self.claim.bundle.get("mcps", []))
                 if item.get("id") == asset_id), None)
            if frozen is None or frozen.get("id") != asset_id:
                raise DomainError("ASSET_SCOPE_FORBIDDEN", "资产不在当前运行固定依赖内", 403)
            identity_fields = ("provider", "base_url") if kind == "model" else ("url", "transport")
            if any(frozen.get(field) != current.config.get(field) for field in identity_fields):
                # 不能把为新端点轮换的密钥发送给旧快照端点；此检查发生在解密和网络请求前。
                raise DomainError("ASSET_ENDPOINT_CHANGED", "连接端点身份已变化，请保存并发布新 Profile 修订，再显式升级会话", 409)
            config = AgentConfigLoader.load(self.claim.bundle["config"]).config
            if kind == "mcp":
                fixed_allowed = STRING_LIST_ADAPTER.validate_python(frozen["allowed_tools"])
                selected = fixed_allowed
                binding = next((item for item in config.tools.mcp_connections if item.connection_id == asset_id), None)
                selected = binding.allowed_tools if binding else []
                if capability is None:
                    # 首次发现也会发送凭据；先确认完整选择仍在实时白名单内，
                    # 不能等 list_tools 返回后才发现已撤权。
                    live_allowed = STRING_LIST_ADAPTER.validate_python(current.config["allowed_tools"])
                    if not (set(selected) & set(fixed_allowed)).issubset(live_allowed):
                        raise DomainError("ASSET_CAPABILITY_REVOKED", "连接能力已被撤销", 403)
                if capability is not None and (capability not in fixed_allowed or capability not in selected):
                    raise DomainError("MCP_TOOL_DENIED", "MCP 工具不在固定授权交集中", 403)
            if asset.kind == AssetKinds.CLI:
                previous = CliBinding.model_validate(frozen["binding"])
                live = CliBinding.model_validate(current.config["binding"])
                if previous.cli != live.cli:
                    raise DomainError("CLI_AUTH", "凭据已失效，请重新认证", 409)
                if previous.credential_generation != live.credential_generation or previous.auth_mode != live.auth_mode:
                    raise DomainError("CLI_AUTH_CHANGED", "认证已更改，请保存并发布新修订，再显式升级会话", 409)
            if kind == "model":
                ModelCatalog.require(current.config, config)
            return await assets.credential(asset_id, asset.kind, actor, capability=capability)
