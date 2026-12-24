"""版本化 Skill 与加密模型/MCP 连接；所有入口共享同一租户校验。"""
import asyncio
import hmac
import json
import time
from collections.abc import Iterable
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.adapters.agent_cli.registry import CliRegistry
from agent_platform.adapters.policy_llm.anthropic_messages import auth_headers
from agent_platform.adapters.policy_llm.model import HttpModelTransport
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import aware, new_id, utcnow
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agent_cli.contracts import (
    AuthMode,
    CliBinding,
    CliLimits,
    CliSecret,
    CliToggle,
    CliUpgrade,
    version_key,
)
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.model_catalog import ModelCatalog
from agent_platform.modules.agents.model_providers import (
    credential_target,
    public_model_config,
    validate_model_preset,
)
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.agents.schemas import (
    AssetVersionQuery,
    CreateSkillCommand,
    MCPConnectionCommand,
    ModelCapabilities,
    ModelCatalogQuery,
    ModelConnectionCommand,
    UpdateMCPConnectionCommand,
    UpdateModelConnectionCommand,
    UpdateSkillAssetCommand,
    UpdateSkillCommand,
)
from agent_platform.modules.agents.skill_package import SkillPackage
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, digest
from agent_platform.shared.network import (
    pin_resolved_url,
    validate_literal_host,
    validate_resolved_target,
    validate_url_syntax,
)
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, STRING_LIST_ADAPTER


class AssetKinds:
    """资产类型参与所有详情查询，避免不同接口串读。"""

    MODEL = "model"
    CLI = "cli"
    AGENT_MODELS = (MODEL, CLI)
    MCP = "mcp"
    SKILL = "skill"


class AgentAssetService:
    """每个请求独立 Session；默认自行提交，Agent/安装用例可显式参与外部事务。

    外部事务模式只 flush，调用方负责资产、审计和工具回执的统一提交；
    连接测试提取配置后结束事务再做网络调用，不能复用为长事务入口。
    """

    def __init__(
        self, session: AsyncSession, settings: Settings, *, autocommit: bool = True,
        cli_registry: CliRegistry | None = None,
    ) -> None:
        self.cli_registry = cli_registry or CliRegistry()
        self.session, self.settings = session, settings
        self.autocommit = autocommit
        self.cipher = Fernet(settings.credential_key.get_secret_value().encode())

    async def get(self, asset_id: str, kind: str | tuple[str, ...], actor: Actor, lock: bool = False,
                  *, metadata_only: bool = False) -> AgentAsset:
        """读取可信租户下的资产；轻量视图禁止延迟加载凭据及版本正文。

        加锁复核必须刷新identity map，不能沿用同一Session在另一事务删除前
        预读的资产；父资源/依赖的锁序仍由用例层负责。
        """
        actor.require(Permission.READ)
        query = select(AgentAsset).where(AgentAsset.uid == parse_public_uid(asset_id), AgentAsset.tenant_id == actor.tenant_id, AgentAsset.kind.in_(kind if isinstance(kind, tuple) else (kind,)))
        if metadata_only:
            query = query.options(load_only(AgentAsset.id, AgentAsset.uid, AgentAsset.name, AgentAsset.description,
                AgentAsset.revision, AgentAsset.enabled, AgentAsset.deleted_at, raiseload=True))
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = await self.session.scalar(query)
        if row is None:
            raise DomainError("ASSET_NOT_FOUND", "资产不存在", 404)
        return row

    async def metadata(self, asset_id: str, kind: str | tuple[str, ...], actor: Actor) -> JsonObject:
        """解析分页以外的已绑定资产标签，只查询一行元数据，不读取固定正文或秘密。"""
        asset = await self.get(asset_id, kind, actor, metadata_only=True)
        return {"id": asset.uid, "name": asset.name, "description": asset.description,
                "revision": asset.revision, "enabled": asset.enabled,
                "deleted_at": aware(asset.deleted_at).isoformat() if asset.deleted_at else None}

    async def revision(self, asset: AgentAsset, revision: int | None = None) -> AgentAssetRevision:
        """读取 immutable 版本，不做 latest 回退。"""
        row = await self.session.scalar(select(AgentAssetRevision).where(
            AgentAssetRevision.asset_id == asset.id,
            AgentAssetRevision.revision == (asset.revision if revision is None else revision)))
        if row is None:
            raise DomainError("ASSET_REVISION_NOT_FOUND", "资产版本不存在", 404)
        return row

    async def describe(self, asset: AgentAsset) -> JsonObject:
        """响应只有 has_credential，明文/密文均不返回。"""
        revision = await self.revision(asset)
        return {"id": asset.uid, "name": asset.name, "description": asset.description,
                "revision": asset.revision, "enabled": asset.enabled,
                "deleted_at": aware(asset.deleted_at).isoformat() if asset.deleted_at else None,
                "has_credential": bool(asset.encrypted_credential), **(public_model_config(revision.config) if asset.kind == AssetKinds.MODEL else revision.config)}

    async def list(self, kind: str | tuple[str, ...], actor: Actor, offset: int, limit: int, *, include_deleted: bool = False, selected_ids: tuple[str, ...] | None = None) -> JsonObject:
        """批量联表避免N+1；Skill目录仅投影元数据，不载入整包正文。

        selected_ids 为调用方可信授权交集，None 表示当前租户全部，空元组不授权；
        过滤先于 count 和分页。total_bytes为MySQL版本JSON文本投影字节，用于目录体积提示；保存预算使用
        SkillPackage的canonical JSON，详情/固定版本才返回完整正文。
        """
        actor.require(Permission.READ)
        predicate = [AgentAsset.tenant_id == actor.tenant_id, AgentAsset.kind.in_(kind if isinstance(kind, tuple) else (kind,))]
        if selected_ids is not None:
            predicate.append(AgentAsset.uid.in_([parse_public_uid(value) for value in selected_ids]))
        if not include_deleted:
            predicate.append(AgentAsset.deleted_at.is_(None))
        total = await self.session.scalar(select(func.count()).select_from(AgentAsset).where(*predicate))
        if kind == AssetKinds.SKILL:
            metadata_rows = (await self.session.execute(select(
                AgentAsset.uid.label("id"), AgentAsset.name, AgentAsset.description, AgentAsset.revision,
                AgentAsset.enabled, AgentAsset.deleted_at,
                (func.coalesce(func.json_length(AgentAssetRevision.config["files"]), 0) + 1).label("file_count"),
                func.octet_length(cast(AgentAssetRevision.config, Text)).label("total_bytes"),
            ).join(AgentAssetRevision, (AgentAssetRevision.asset_id == AgentAsset.id)
                & (AgentAssetRevision.revision == AgentAsset.revision))
                .where(*predicate).order_by(AgentAsset.created_at.desc(), AgentAsset.id.desc()).offset(offset).limit(limit))).all()
            return {"items": [{"id": row.id, "name": row.name, "description": row.description,
                "revision": row.revision, "enabled": row.enabled,
                "deleted_at": aware(row.deleted_at).isoformat() if row.deleted_at else None, "file_count": row.file_count,
                "total_bytes": row.total_bytes} for row in metadata_rows], "total": total or 0}
        rows = (await self.session.execute(select(AgentAsset, AgentAssetRevision).join(AgentAssetRevision,
            (AgentAssetRevision.asset_id == AgentAsset.id) & (AgentAssetRevision.revision == AgentAsset.revision))
            .where(*predicate).order_by(AgentAsset.created_at.desc(), AgentAsset.id.desc()).offset(offset).limit(limit))).all()
        return {"items": [{"id": asset.uid, "name": asset.name, "description": asset.description,
            "revision": asset.revision, "enabled": asset.enabled,
            "deleted_at": aware(asset.deleted_at).isoformat() if asset.deleted_at else None, "has_credential": bool(asset.encrypted_credential),
            **self._list_config(asset.kind, revision.config, include_binding=kind == AssetKinds.CLI)} for asset, revision in rows], "total": total or 0}

    @staticmethod
    def _list_config(kind: str, config: JsonObject, *, include_binding: bool) -> JsonObject:
        """混合模型目录只返回选择器所需公开信息。内部 CLI 服务单独解析绑定。"""
        if kind == AssetKinds.MODEL:
            return public_model_config(config)
        if kind == AssetKinds.CLI and not include_binding:
            return {"provider": CliLimits.PROVIDER, "model_ids": config["model_ids"]}
        return config

    async def model_catalog(self, asset_id: str, query: ModelCatalogQuery, actor: Actor) -> JsonObject:
        """固定修订模型目录；有界投影不解密凭据或发送供应商网络请求。"""
        asset = await self.get(asset_id, AssetKinds.AGENT_MODELS, actor)
        selected = await self.revision(asset, query.revision)
        identifiers = STRING_LIST_ADAPTER.validate_python(selected.config["model_ids"])
        overrides = JSON_OBJECT_ADAPTER.validate_python(selected.config.get("model_capabilities", {}))
        return {"asset_id": asset.uid, "revision": selected.revision, "provider": selected.config["provider"],
                "base_url": selected.config["base_url"], "enabled": asset.enabled,
                "items": [{"model_id": name, "capabilities": ModelCatalog.capabilities(selected.config, name).model_dump(mode="json"),
                           "capability_source": "model" if name in overrides else "connection"} for name in identifiers[query.offset:query.offset + query.limit]],
                "total": len(identifiers)}

    async def create_model(self, command: ModelConnectionCommand, actor: Actor) -> JsonObject:
        """登记 OpenAI 兼容端点；不会把 API key 混入配置版本。"""
        actor.require(Permission.CONNECTION_MANAGE)
        self.validate_url(command.base_url, allowlist=self.settings.outbound_host_allowlist)
        config = command.model_dump(mode="json", exclude={"credential", "name"})
        validate_model_preset(config)
        ModelCatalog.validate(config)
        return await self._create(AssetKinds.MODEL, command.name, "", config, command.credential.model_dump(), actor)

    def _check_cli_auth(self, binding: CliBinding, secret: CliSecret | None = None) -> None:
        """复核厂商与授权，避免验证结束到持锁提交之间发生撤权或目标变更。"""
        if secret and secret.cli != binding.cli:
            raise DomainError("CLI_AUTH", "凭据已失效，请重新认证", 409)
        if binding.auth_mode == AuthMode.DEVICE and not self.cli_registry.device_available(
            self.settings.agent_cli, binding.cli, binding.release, binding.model_id
        ):
            raise DomainError("CLI_LOGIN_UNAVAILABLE", "镜像或模型的官方登录审批已失效", 409)

    async def create_cli(self, name: str, binding: CliBinding, actor: Actor, *, secret: CliSecret) -> JsonObject:
        """仅供受管接入用例调用，凭据同模型连接加密，独立类型隔离 HTTP 和策略 LLM。"""
        actor.require(Permission.CONNECTION_MANAGE)
        if binding.auth_mode != secret.mode:
            raise DomainError("CLI_AUTH", "凭据已失效，请重新认证", 409)
        self._check_cli_auth(binding, secret)
        if secret.mode == AuthMode.DEVICE:
            binding = binding.model_copy(update={"device_owner_uid": actor.id})
        config: JsonObject = {
            "provider": CliLimits.PROVIDER, "base_url": f"cli://{binding.cli.value}",
            "model_ids": [binding.model_id], "binding": binding.model_dump(mode="json"),
            "capabilities": ModelCapabilities.unverified().model_dump(mode="json"),
        }
        uid = new_id()
        return await self._create(AssetKinds.CLI, name, "", config,
            dict(secret.envelope(actor.tenant_id, uid, actor.internal_id)), actor, asset_uid=uid)

    @staticmethod
    def require_reactivation_owner(binding: CliBinding, actor: Actor) -> None:
        """停用后不再有密文可复核。旧版未留归属的停用账号须另建连接，不能由首个请求认领。"""
        if binding.auth_mode == AuthMode.DEVICE and (
            actor.kind != "human" or binding.device_owner_uid != actor.id
        ):
            raise DomainError("CLI_OWNER", "仅原授权本人可重新认证，归属未知时请新建连接", 403)

    async def _authorize_cli_revision(
        self, asset: AgentAsset, binding: CliBinding, actor: Actor, *, emergency: bool
    ) -> None:
        """锁内复核所有写入。管理员仅显式应急吊销时可跳过解密，不获得使用权。"""
        if emergency:
            actor.require(Permission.SECURITY_MANAGE)
            if actor.kind != "human" or not actor.is_admin or binding.auth_mode != AuthMode.DEVICE:
                raise DomainError("CLI_REVOKE_DENIED", "仅管理员可应急吊销官方账号连接", 403)
            return
        if binding.auth_mode != AuthMode.DEVICE:
            return
        if asset.enabled or asset.encrypted_credential:
            await self.credential(asset.uid, AssetKinds.CLI, actor)
        else:
            self.require_reactivation_owner(binding, actor)

    async def revise_cli(self, asset_id: str, command: CliToggle | CliUpgrade | CliSecret, actor: Actor) -> JsonObject:
        """行锁内重新定位已批准目标。只替换当前密文，认证变更提高代数，旧快照不能获得新凭据。"""
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self.get(asset_id, AssetKinds.CLI, actor, lock=True)
        self.assert_mutable(asset)
        if asset.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "CLI 连接已修改，请刷新后再确认", 409)
        config = dict((await self.revision(asset)).config)
        binding = CliBinding.model_validate(config["binding"])
        emergency = isinstance(command, CliToggle) and command.emergency_revoke
        if isinstance(command, CliToggle):
            if command.enabled == asset.enabled:
                raise DomainError("CLI_STATE_UNCHANGED", "连接已处于该状态，无需重复操作", 409)
            if emergency and command.enabled:
                raise DomainError("CLI_REVOKE_DENIED", "应急吊销不能用于启用连接", 403)
        await self._authorize_cli_revision(asset, binding, actor, emergency=emergency)
        if isinstance(command, CliSecret):
            binding = binding.model_copy(update={
                "auth_mode": command.mode, "credential_generation": asset.revision + 1,
                "device_owner_uid": actor.id if command.mode == AuthMode.DEVICE else None,
            })
            self._check_cli_auth(binding, command)
            envelope = command.envelope(actor.tenant_id, asset.uid, actor.internal_id)
            asset.encrypted_credential = self._encrypt_credential(AssetKinds.CLI, dict(envelope))
            asset.enabled = True
        elif isinstance(command, CliToggle):
            if command.enabled and not asset.encrypted_credential:
                raise DomainError("CLI_REAUTH_REQUIRED", "凭据已清除，请重新认证以启用", 409)
            if not command.enabled:
                # 本人停用时顺带补齐早期没有公开归属的修订，紧急吊销不能改写归属。
                if binding.auth_mode == AuthMode.DEVICE and not emergency:
                    binding = binding.model_copy(update={"device_owner_uid": actor.id})
                asset.encrypted_credential = None
                binding = binding.model_copy(update={"credential_generation": asset.revision + 1})
            asset.enabled = command.enabled
        else:
            target = self.settings.agent_cli.target(binding.cli, command.target_version)
            if not asset.enabled or version_key(target.version) <= version_key(binding.release.version):
                raise DomainError("CLI_UPDATE_INVALID", "连接已停用或没有可升级版本", 409)
            binding = binding.model_copy(update={"release": target})
            self._check_cli_auth(binding)
        config["binding"] = binding.model_dump(mode="json")
        asset.revision += 1
        self.session.add(AgentAssetRevision(asset_id=asset.id, revision=asset.revision,
            config=config, digest=digest(config)))
        action = "agent_asset.cli.emergency_revoke" if emergency else "agent_asset.cli.update"
        record_audit(self.session, actor, AuditEvent(action=action, resource_id=asset.uid,
            payload={"revision": asset.revision, "enabled": asset.enabled, "version": binding.release.version,
                     "auth_mode": binding.auth_mode.value, "credential_rotated": isinstance(command, CliSecret)}))
        await self._finish()
        return await self.describe(asset)

    async def create_mcp(self, command: MCPConnectionCommand, actor: Actor) -> JsonObject:
        """MCP 地址仅由连接管理员登记，允许工具也在连接端收紧。"""
        actor.require(Permission.CONNECTION_MANAGE)
        self.validate_url(command.url, allowlist=self.settings.outbound_host_allowlist)
        config = command.model_dump(mode="json", exclude={"credential", "name"})
        return await self._create(AssetKinds.MCP, command.name, "", config,
                                  command.credential.model_dump() if command.credential else None, actor)

    async def create_skill(self, command: CreateSkillCommand, actor: Actor) -> JsonObject:
        """保存整个有界文本包，入口与附属文件同一事务产生首个修订。"""
        actor.require(Permission.EDIT)
        package = SkillPackage.create(command.content, tuple(command.files))
        return await self._create(AssetKinds.SKILL, command.name, command.description, package.to_config(), None, actor)

    async def create_builtin_skill(self, command: CreateSkillCommand, actor: Actor, *, asset_uid: str) -> JsonObject:
        """部署安装专用受信入口；稳定标识不进入 HTTP/模型 schema，冲突由安装用例处理。

        同普通创建使用包校验和审计；autocommit=False 时加入调用方短事务，
        安装用例必须自行核验部署管理员并处理并发唯一键冲突。
        """
        actor.require(Permission.EDIT)
        normalized_uid = parse_public_uid(asset_uid)
        if normalized_uid is None:
            raise DomainError("INVALID_ASSET_ID", "内置资产标识必须为有效 UUID")
        package = SkillPackage.create(command.content, tuple(command.files))
        return await self._create(AssetKinds.SKILL, command.name, command.description,
                                  package.to_config(), None, actor, asset_uid=normalized_uid)

    async def _finish(self) -> None:
        """默认维持 HTTP 提交；Agent/安装用例仅 flush，与审计及回执原子提交。"""
        if self.autocommit:
            await self.session.commit()
        else:
            await self.session.flush()

    def _encrypt_credential(self, kind: str, credential: JsonObject) -> str:
        """按实际 Fernet 密文大小校验，覆盖封装转义和加密膨胀，避免数据库截断或报错。"""
        encrypted = self.cipher.encrypt(canonical_json(credential).encode())
        if kind == AssetKinds.CLI and len(encrypted) > CliLimits.MAX_ENCRYPTED_BYTES:
            raise DomainError("CLI_CREDENTIAL_LIMIT", "认证文件加密后超出存储上限", 422)
        return encrypted.decode()

    async def _create(self, kind: str, name: str, description: str, config: JsonObject,
                      credential: JsonObject | None, actor: Actor, *, asset_uid: str | None = None) -> JsonObject:
        asset = AgentAsset(uid=asset_uid or new_id(), tenant_id=actor.tenant_id, kind=kind, name=name, description=description,
            revision=1, enabled=True, encrypted_credential=self._encrypt_credential(kind, credential) if credential else None)
        self.session.add(asset)
        await self.session.flush()
        self.session.add(AgentAssetRevision(asset_id=asset.id, revision=1, config=config, digest=digest(config)))
        record_audit(self.session, actor, AuditEvent(action=f"agent_asset.{kind}.create", resource_id=asset.uid))
        await self._finish()
        return await self.describe(asset)

    @staticmethod
    def assert_mutable(asset: AgentAsset) -> None:
        """软删仅保留历史读取，不允许修改、启用或新网络调用。"""
        if asset.deleted_at is not None:
            raise DomainError("ASSET_DELETED", "资源已删除，仅可查看历史记录", 409)

    async def delete(self, asset_id: str, kind: str, command: DeleteAssetCommand, actor: Actor) -> JsonObject:
        """只软删元数据并撤销live能力，不改变修订、依赖快照或加密凭据。"""
        actor.require(Permission.EDIT if kind == AssetKinds.SKILL else Permission.CONNECTION_MANAGE)
        asset = await self.get(asset_id, kind, actor, lock=True)
        if asset.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "资源已被修改，请刷新后重新确认", 409)
        if asset.deleted_at is None:
            asset.deleted_at = utcnow()
            asset.enabled = False
            record_audit(self.session, actor, AuditEvent(action=f"agent_asset.{kind}.delete", resource_id=asset.uid,
                payload={"revision": asset.revision, "reason": command.reason}))
        await self._finish()
        return await self.describe(asset)

    async def update_model(self, asset_id: str, command: UpdateModelConnectionCommand, actor: Actor) -> JsonObject:
        """更新非秘密配置和可选密钥；旧配置保留，credential 不入版本与审计。"""
        return await self._update(asset_id, AssetKinds.MODEL, command, actor)

    async def update_mcp(self, asset_id: str, command: UpdateMCPConnectionCommand, actor: Actor) -> JsonObject:
        """工具白名单和连接启停每次实际调用重验，更新不替换已冻结目录。"""
        return await self._update(asset_id, AssetKinds.MCP, command, actor)

    async def update_skill_asset(self, asset_id: str, command: UpdateSkillAssetCommand, actor: Actor) -> JsonObject:
        """按同一 CAS 修改 Skill 内容、名称或启停，已固定内容不会被覆盖。"""
        return await self._update(asset_id, AssetKinds.SKILL, command, actor)

    async def update_skill(self, asset_id: str, command: UpdateSkillCommand, actor: Actor) -> JsonObject:
        """兼容原内容版本接口，复用统一资产 CAS 用例。"""
        return await self.update_skill_asset(asset_id, UpdateSkillAssetCommand.model_validate(command.model_dump(exclude_unset=True)), actor)

    async def _update(self, asset_id: str, kind: str,
                      command: UpdateModelConnectionCommand | UpdateMCPConnectionCommand | UpdateSkillAssetCommand,
                      actor: Actor) -> JsonObject:
        actor.require(Permission.EDIT if kind == AssetKinds.SKILL else Permission.CONNECTION_MANAGE)
        asset = await self.get(asset_id, kind, actor, lock=True)
        self.assert_mutable(asset)
        if asset.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "资产已被修改，请刷新后重试", 409)
        current = await self.revision(asset)
        # Skill的files省略表示保留；能力声明则必须保存完整false缺省，
        # 否则历史读取型会把缺失布尔重新解释为旧的支持能力。
        changes = command.model_dump(mode="json", exclude_none=True, exclude_unset=isinstance(command, UpdateSkillAssetCommand),
            exclude={"expected_revision", "name", "description", "enabled", "credential"})
        config = {**current.config, **changes}
        if kind == AssetKinds.SKILL:
            config = {**config, **SkillPackage.from_config(config).to_config()}
        if kind == AssetKinds.MODEL:
            validate_model_preset(config)
            ModelCatalog.validate(config)
            if (
                isinstance(command, UpdateModelConnectionCommand)
                and asset.encrypted_credential
                and credential_target(current.config) != credential_target(config)
            ):
                previous = json.loads(self.cipher.decrypt(asset.encrypted_credential.encode()))
                if previous.get("api_key") and (
                    command.credential is None or hmac.compare_digest(
                        str(previous["api_key"]).encode(), command.credential.api_key.encode()
                    )
                ):
                    raise DomainError("MODEL_CREDENTIAL_REQUIRED", "修改模型服务地址所属站点或协议时，请填写新目标的 API Key", 422)
        if kind in {AssetKinds.MODEL, AssetKinds.MCP}:
            self.validate_url(
                str(config["base_url" if kind == AssetKinds.MODEL else "url"]),
                allowlist=self.settings.outbound_host_allowlist,
            )
        if command.name is not None:
            asset.name = command.name
        if command.enabled is not None:
            asset.enabled = command.enabled
        if isinstance(command, UpdateSkillAssetCommand) and command.description is not None:
            asset.description = command.description
        credential = command.credential if isinstance(command, (UpdateModelConnectionCommand, UpdateMCPConnectionCommand)) else None
        mcp_endpoint_changed = (
            kind == AssetKinds.MCP
            and isinstance(command, UpdateMCPConnectionCommand)
            and current.config.get("url") != config.get("url")
        )
        # MCP 凭据绑定远端身份。地址变更时，缺省凭据表示明确清除旧令牌，
        # 防止把旧站点的 Bearer 令牌误发到新站点；需要认证时管理员必须在
        # 同一修订请求中重新填写 credential。
        credential_cleared = mcp_endpoint_changed and credential is None and asset.encrypted_credential is not None
        if credential_cleared:
            asset.encrypted_credential = None
        if credential is not None:
            asset.encrypted_credential = self.cipher.encrypt(canonical_json(credential.model_dump()).encode()).decode()
        asset.revision += 1
        self.session.add(AgentAssetRevision(asset_id=asset.id, revision=asset.revision, config=config, digest=digest(config)))
        record_audit(self.session, actor, AuditEvent(action=f"agent_asset.{kind}.update", resource_id=asset.uid,
            payload={"revision": asset.revision, "changed_fields": sorted(command.model_fields_set - {"expected_revision"}),
                "credential_rotated": credential is not None,
                "credential_cleared": credential_cleared}))
        await self._finish()
        return await self.describe(asset)

    async def versions(self, asset_id: str, kind: str, actor: Actor) -> JsonObject:
        """仅返回受权资产版本，最多展示最近一百个版本。"""
        asset = await self.get(asset_id, kind, actor)
        rows = (await self.session.scalars(select(AgentAssetRevision).where(AgentAssetRevision.asset_id == asset.id)
            .order_by(AgentAssetRevision.revision.desc()).limit(100))).all()
        return {"items": [{"revision": row.revision, "digest": row.digest, **row.config} for row in rows], "total": len(rows)}

    async def version_options(self, asset_id: str, kind: str, query: AssetVersionQuery, actor: Actor) -> JsonObject:
        """完整历史的有界元数据页，total 与页使用同一资产过滤。"""
        asset = await self.get(asset_id, kind, actor)
        predicate = AgentAssetRevision.asset_id == asset.id
        total = await self.session.scalar(select(func.count()).select_from(AgentAssetRevision).where(predicate))
        rows = (await self.session.execute(select(AgentAssetRevision.revision, AgentAssetRevision.digest,
            AgentAssetRevision.created_at).where(predicate).order_by(AgentAssetRevision.revision.desc())
            .offset(query.offset).limit(query.limit))).all()
        return {"items": [{"revision": row.revision, "digest": row.digest,
            "created_at": aware(row.created_at).isoformat()} for row in rows], "total": total or 0}

    async def version_detail(self, asset_id: str, kind: str, revision: int, actor: Actor) -> JsonObject:
        """读取选中的不可变正文；不存在的历史版本不能偷偷回退当前版本。"""
        asset = await self.get(asset_id, kind, actor)
        row = await self.revision(asset, revision)
        return {"asset_id": asset.uid, "revision": row.revision, "digest": row.digest,
                "created_at": aware(row.created_at).isoformat(), "config": row.config}

    async def mcp_catalog(self, asset_id: str, query: ModelCatalogQuery, actor: Actor) -> JsonObject:
        """登记白名单与网络发现明确区分；不解密、握手或返回凭据引用。"""
        asset = await self.get(asset_id, AssetKinds.MCP, actor)
        revision = await self.revision(asset, query.revision)
        allowed = STRING_LIST_ADAPTER.validate_python(revision.config["allowed_tools"])
        return {"asset_id": asset.uid, "revision": revision.revision, "digest": revision.digest,
            "transport": revision.config["transport"], "enabled": asset.enabled,
            "has_credential": bool(asset.encrypted_credential), "schema_discovery": "runtime",
            "items": [{"name": name} for name in allowed[query.offset:query.offset + query.limit]], "total": len(allowed)}

    async def credential(self, asset_id: str, kind: str, actor: Actor, *, capability: str | None = None) -> JsonObject:
        """实际调用前读取有效资产和当前密钥；不可返回给模型或浏览器。"""
        asset = await self.get(asset_id, kind, actor)
        self.assert_mutable(asset)
        if not asset.enabled:
            raise DomainError("ASSET_DISABLED", "连接已停用", 403)
        if capability is not None:
            current = await self.revision(asset)
            capability_key = "model_ids" if kind in AssetKinds.AGENT_MODELS else "allowed_tools"
            allowed = STRING_LIST_ADAPTER.validate_python(current.config.get(capability_key, []))
            if capability not in allowed:
                raise DomainError("ASSET_CAPABILITY_REVOKED", "连接能力已被撤销", 403)
        secret: JsonObject = json.loads(self.cipher.decrypt(asset.encrypted_credential.encode())) if asset.encrypted_credential else {}
        if asset.kind == AssetKinds.CLI:
            binding = CliBinding.model_validate((await self.revision(asset)).config["binding"])
            # 未绑定厂商的历史密文无法证明归属，禁止经任何适配器继续发送。
            if (
                secret.get("cli") != binding.cli.value or binding.auth_mode.value not in secret
                or secret.get("tenant") != actor.tenant_id or secret.get("asset") != asset.uid
                or secret.get("generation") != binding.credential_generation
            ):
                raise DomainError("CLI_AUTH", "凭据已失效，请重新认证", 409)
            if binding.auth_mode == AuthMode.DEVICE and (
                actor.kind != "human" or secret.get("owner") != actor.internal_id
            ):
                raise DomainError("CLI_OWNER", "官方账号连接仅允许授权本人使用", 403)
        return secret

    async def test_model(self, asset_id: str, actor: Actor, *, model_id: str | None = None) -> JsonObject:
        """释放数据库事务后使用当前凭据测试。指定模型时只发一条固定消息，仅返回回执摘要。"""
        actor.require(Permission.CONNECTION_MANAGE)
        asset = await self.get(asset_id, AssetKinds.MODEL, actor)
        config = (await self.revision(asset)).config
        secret = await self.credential(asset_id, AssetKinds.MODEL, actor, capability=model_id)
        provider = str(config.get("provider", "openai-compatible"))
        await self.session.rollback()
        started = time.monotonic()
        try:
            async with asyncio.timeout(15), httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
                if model_id is not None:
                    await HttpModelTransport(
                        client,
                        max_bytes=65536,
                        allowed_hosts=tuple(self.settings.outbound_host_allowlist),
                    ).complete(
                        {"model": model_id, "messages": [{"role": "user", "content": "Reply with OK."}], "max_tokens": 64},
                        base_url=str(config["base_url"]), api_key=str(secret["api_key"]), request_seconds=12, provider=provider)
                    return {"status": "SUCCEEDED", "model_ids": [model_id], "model_id": model_id,
                            "latency_ms": round((time.monotonic() - started) * 1000)}
                base_url = str(config["base_url"])
                addresses = await validate_resolved_target(
                    base_url, allowlist=self.settings.outbound_host_allowlist
                )
                pinned_url, host_header = pin_resolved_url(base_url, addresses)
                request_headers = auth_headers(provider, str(secret["api_key"]))
                request_headers["Host"] = host_header
                async with client.stream(
                    "GET",
                    f"{pinned_url.rstrip('/')}/models",
                    headers=request_headers,
                    extensions={"sni_hostname": urlsplit(base_url).hostname or ""},
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 1048576:
                            raise DomainError("MODEL_RESPONSE_TOO_LARGE", "模型连接测试响应超限", 502)
                    payload = json.loads(body)
            return {"status": "SUCCEEDED", "model_ids": [str(model["id"]) for model in payload.get("data", [])]}
        except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise DomainError("MODEL_CONNECTION_FAILED", "模型连接测试失败，请检查地址、凭据与模型服务", 502) from error

    @staticmethod
    def validate_url(value: str, *, allowlist: Iterable[str] = ()) -> None:
        """禁止凭据和特殊文字地址，实际 DNS 地址在建立 MCP 会话前再次复核。"""
        validate_url_syntax(value)
        hostname = urlsplit(value).hostname
        if hostname is not None:
            validate_literal_host(hostname, allowlist)
