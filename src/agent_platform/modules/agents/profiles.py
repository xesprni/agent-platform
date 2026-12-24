"""Agent 草稿、发布和版本固定；配置校验与 SDK 装配互相隔离。"""
import json
from importlib.metadata import version

from pydantic import TypeAdapter
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from agent_platform.adapters.agent_runtime.skill_files import SkillFileProjection
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import aware, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.knowledge_assets import require_spaces
from agent_platform.modules.agents.model_catalog import ModelCatalog
from agent_platform.modules.agents.model_limits import ModelRequestLimits
from agent_platform.modules.agents.models import AgentAsset, AgentProfile, AgentProfileRevision
from agent_platform.modules.agents.policy_access import AgentPolicyAccess
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.prompt_contract import PromptContractService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    AgentDependencyBindings,
    AgentListQuery,
    AgentVersionQuery,
    CreateAgentCommand,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.agents.tool_names import PolicyToolNames
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.agents.tools.skills import SkillToolNames
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.connections.doris_models import DorisGrant
from agent_platform.modules.connections.doris_schemas import DatabaseToolNames
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.lists.service import ListService
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.schemas import (
    JSON_OBJECT_ADAPTER,
    JSON_OBJECT_LIST_ADAPTER,
    STRING_LIST_ADAPTER,
)


class AgentProfileService:
    """保存 immutable revision；编辑与发布使用同一 Profile 行锁串行化。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session, self.settings = session, settings
        self.assets = AgentAssetService(session, settings)

    async def get(self, profile_id: str, actor: Actor, lock: bool = False) -> AgentProfile:
        """跨租户资源统一返回不存在。"""
        return await AgentProfileAccess.require(self.session, profile_id, actor, lock=lock)

    async def revision(self, profile: AgentProfile, revision: int) -> AgentProfileRevision:
        """固定版本无法加载时失败，不切换 latest。"""
        row = await self.session.scalar(select(AgentProfileRevision).where(
            AgentProfileRevision.profile_id == profile.id, AgentProfileRevision.revision == revision))
        if row is None:
            raise DomainError("AGENT_REVISION_NOT_FOUND", "Agent 版本不存在", 404)
        return row

    async def describe(self, profile: AgentProfile) -> JsonObject:
        """详情默认读取当前草稿，并显式显示生效版本。"""
        revision = await self.revision(profile, profile.revision)
        return {"id": profile.uid, "name": profile.name, "description": profile.description, "enabled": profile.enabled,
                "revision": profile.revision, "active_revision": profile.active_revision,
                "deleted_at": aware(profile.deleted_at).isoformat() if profile.deleted_at else None, "config": revision.config,
                "owner_id": await self.session.scalar(select(Identity.uid).where(Identity.id == profile.owner_id)), "visibility": profile.visibility, "schema_version": revision.schema_version,
                "dependency_bindings": revision.dependency_bindings,
                "dependency_notice": await self._detail_notice(profile, revision), "execution_available": profile.deleted_at is None and self._execution_available(revision)}

    async def _detail_notice(self, profile: AgentProfile, revision: AgentProfileRevision) -> str | None:
        """仅编辑详情额外查询已固定的 CLI 最新修订，列表不逐行查依赖，历史绑定不变。"""
        notice = self._dependency_notice(revision)
        if notice or not revision.dependency_bindings:
            return notice
        fixed = AgentDependencyBindings.model_validate(revision.dependency_bindings)
        model = AgentConfigLoader.load(revision.config, revision.schema_version).config.model
        latest = await self.session.scalar(select(AgentAsset.revision).where(
            AgentAsset.tenant_id == profile.tenant_id, AgentAsset.kind == AssetKinds.CLI,
            AgentAsset.uid == parse_public_uid(model.connection_id),
            AgentAsset.enabled.is_(True), AgentAsset.deleted_at.is_(None)))
        if latest is not None and latest > fixed.model_revision:
            return (f"当前 CLI 固定在 r{fixed.model_revision}，连接最新为 r{latest}。"
                    "请先保存草稿再发布，已有会话需显式升级或新建会话。")
        return None

    async def list(self, actor: Actor, query: AgentListQuery) -> JsonObject:
        """数据库先筛选再分页，计数与列表共用条件；协作资格只看生效修订。

        普通目录保留草稿展示。协作目录还要求启用、已发布、固定依赖、当前可执行
        协议及精确策略授权；不检查或执行外部资源，真正运行仍重新验证权限。
        """
        actor.require(Permission.READ)
        active_revision = aliased(AgentProfileRevision)
        conditions = [AgentProfileAccess.visible_condition(actor)]
        if query.profile_id is not None:
            conditions.append(AgentProfile.uid == parse_public_uid(query.profile_id))
        if not query.include_deleted:
            conditions.append(AgentProfile.deleted_at.is_(None))
        if query.policy_id is not None:
            conditions.extend([
                AgentProfile.enabled.is_(True),
                active_revision.published.is_(True),
                active_revision.schema_version == AgentConfigLoader.SCHEMA_VERSION,
                active_revision.config["schema_version"].as_integer() == AgentConfigLoader.SCHEMA_VERSION,
                active_revision.config["prompt"]["protocol_version"].as_integer() == AgentConfigLoader.PROMPT_PROTOCOL_VERSION,
                func.json_type(active_revision.dependency_bindings) == "OBJECT",
                or_(
                    active_revision.config["permissions"]["policy_scope"].as_string() == "tenant",
                    func.json_contains(active_revision.config["permissions"]["policy_ids"], json.dumps(query.policy_id)) == 1,
                ),
            ])
        statement = (select(AgentProfile, AgentProfileRevision, active_revision.config, Identity.uid)
            .join(Identity, Identity.id == AgentProfile.owner_id)
            .join(AgentProfileRevision, (AgentProfileRevision.profile_id == AgentProfile.id)
                  & (AgentProfileRevision.revision == AgentProfile.revision))
            .outerjoin(active_revision, (active_revision.profile_id == AgentProfile.id)
                       & (active_revision.revision == AgentProfile.active_revision))
            .where(*conditions))
        total = await self.session.scalar(select(func.count()).select_from(statement.subquery()))
        rows = (await self.session.execute(statement.order_by(AgentProfile.created_at.desc(), AgentProfile.id.desc())
            .offset(query.offset).limit(query.limit))).all()
        return JSON_OBJECT_ADAPTER.validate_python({"items": [{"id": row.uid, "name": row.name, "description": row.description, "enabled": row.enabled,
            "revision": row.revision, "active_revision": row.active_revision,
            "deleted_at": aware(row.deleted_at).isoformat() if row.deleted_at else None, "config": revision.config,
            "owner_id": owner_uid, "visibility": row.visibility, "schema_version": revision.schema_version,
            "dependency_bindings": revision.dependency_bindings, "dependency_notice": self._dependency_notice(revision),
            "execution_available": row.deleted_at is None and self._execution_available(revision),
            "active_policy_ids": AgentConfigLoader.policy_ids(active_config),
            "active_policy_scope": AgentConfigLoader.policy_scope(active_config)
            } for row, revision, active_config, owner_uid in rows], "total": total or 0})

    async def create(self, command: CreateAgentCommand, actor: Actor) -> JsonObject:
        """创建未发布草稿；保存不会自动开放运行权限。"""
        actor.require(Permission.EDIT)
        self._validate_tools(command.config)
        PromptContractService.configuration(command.config)
        profile = AgentProfile(uid=new_id(), tenant_id=actor.tenant_id, owner_id=actor.internal_id,
            name=command.name, description=command.description, visibility=command.visibility, revision=1, enabled=True)
        self.session.add(profile)
        await self.session.flush()
        self._add_revision(profile, command.config, actor)
        record_audit(self.session, actor, AuditEvent(action="agent.create", resource_id=profile.uid))
        await self.session.commit()
        return await self.describe(profile)

    @staticmethod
    def assert_mutable(profile: AgentProfile) -> None:
        """历史仍可读，删除不允许新配置、发布、回退或接受运行。"""
        if profile.deleted_at is not None:
            raise DomainError("AGENT_DELETED", "Agent 已删除，仅可查看历史记录", 409)

    async def update(self, profile_id: str, command: UpdateAgentCommand, actor: Actor) -> JsonObject:
        """CAS 保存产生新版本；运行中的任务继续使用已经固定的版本。"""
        actor.require(Permission.EDIT)
        self._validate_tools(command.config)
        PromptContractService.configuration(command.config)
        profile = await self.get(profile_id, actor, lock=True)
        self.assert_mutable(profile)
        if profile.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "Agent 配置已被修改，请刷新", 409)
        current = await self.revision(profile, profile.revision)
        AgentConfigLoader.load(current.config, current.schema_version)
        previous_visibility = profile.visibility
        for name in ("name", "description", "enabled", "visibility"):
            value = getattr(command, name)
            if value is not None:
                setattr(profile, name, value)
        profile.revision += 1
        self._add_revision(profile, command.config, actor)
        record_audit(self.session, actor, AuditEvent(action="agent.save", resource_id=profile.uid, payload={"revision": profile.revision, "previous_visibility": previous_visibility, "visibility": profile.visibility}))
        await self.session.commit()
        return await self.describe(profile)

    def _add_revision(self, profile: AgentProfile, config: AgentConfig, actor: Actor) -> None:
        payload = AgentConfigLoader.for_new_revision(config).model_dump(mode="json")
        self.session.add(AgentProfileRevision(profile_id=profile.id, revision=profile.revision,
            schema_version=payload["schema_version"], config=payload, digest=digest(payload), creator_id=actor.internal_id))

    async def publish(self, profile_id: str, expected_revision: int, actor: Actor) -> JsonObject:
        """发布前完成能力/资产/授权校验，生效指针与审计同事务提交。"""
        actor.require(Permission.PUBLISH)
        profile = await self.get(profile_id, actor, lock=True)
        self.assert_mutable(profile)
        if profile.revision != expected_revision:
            raise DomainError("REVISION_CONFLICT", "Agent 配置已被修改，请刷新", 409)
        snapshot = await self.snapshot(profile, expected_revision, actor, debug=True)
        revision = await self.revision(profile, expected_revision)
        if revision.dependency_bindings is None:
            model = JSON_OBJECT_ADAPTER.validate_python(snapshot["model"])
            mcps = JSON_OBJECT_LIST_ADAPTER.validate_python(snapshot["mcps"])
            revision.dependency_bindings = AgentDependencyBindings(
                model_revision=TypeAdapter(int).validate_python(model["revision"]),
                mcp_revisions={str(item["id"]): TypeAdapter(int).validate_python(item["revision"]) for item in mcps},
            ).model_dump(mode="json")
            revision.digest = digest({"config": revision.config, "dependency_bindings": revision.dependency_bindings})
        revision.published = True
        profile.active_revision = revision.revision
        record_audit(self.session, actor, AuditEvent(action="agent.publish", resource_id=profile.uid,
            payload={"revision": revision.revision, "digest": revision.digest}))
        await self.session.commit()
        return await self.describe(profile)

    async def rollback(self, profile_id: str, revision_number: int, actor: Actor) -> JsonObject:
        """只允许回退曾发布且当前仍合法的版本；重新校验已经撤销的依赖。"""
        actor.require(Permission.PUBLISH)
        profile = await self.get(profile_id, actor, lock=True)
        self.assert_mutable(profile)
        revision = await self.revision(profile, revision_number)
        if not revision.published:
            raise DomainError("AGENT_NOT_PUBLISHED", "不能回退到未发布草稿", 409)
        await self.snapshot(profile, revision_number, actor)
        profile.active_revision = revision_number
        record_audit(self.session, actor, AuditEvent(action="agent.rollback", resource_id=profile.uid, payload={"revision": revision_number}))
        await self.session.commit()
        return await self.describe(profile)

    async def versions(self, profile_id: str, actor: Actor, query: AgentVersionQuery | None = None) -> JsonObject:
        """先按发布事实过滤再分页，total为全部匹配数量而非当前页长度。"""
        profile = await self.get(profile_id, actor)
        query = query or AgentVersionQuery()
        predicate = [AgentProfileRevision.profile_id == profile.id]
        if query.published is not None:
            predicate.append(AgentProfileRevision.published.is_(query.published))
        total = await self.session.scalar(select(func.count()).select_from(AgentProfileRevision).where(*predicate))
        rows = (await self.session.scalars(select(AgentProfileRevision).where(*predicate)
            .order_by(AgentProfileRevision.revision.desc()).offset(query.offset).limit(query.limit))).all()
        return {"items": [self.describe_revision(row) for row in rows], "total": total or 0}

    async def version(self, profile_id: str, revision_number: int, actor: Actor) -> JsonObject:
        """按明确修订读取原始事实，不扫描最近版本，不要求此版本已发布。"""
        profile = await self.get(profile_id, actor)
        return self.describe_revision(await self.revision(profile, revision_number))

    @classmethod
    def describe_revision(cls, row: AgentProfileRevision) -> JsonObject:
        """不对历史config执行model_dump，避免兼容默认值改变原始内容。"""
        return {"revision": row.revision, "digest": row.digest, "published": row.published,
                "schema_version": row.schema_version, "config": row.config,
                "dependency_bindings": row.dependency_bindings, "dependency_notice": cls._dependency_notice(row)}

    async def snapshot(
        self,
        profile: AgentProfile,
        revision_number: int,
        actor: Actor,
        debug: bool = False,
        *,
        external_bot: bool = False,
    ) -> JsonObject:
        """解析完整固定快照；调用方事务按Profile→资产→策略序持锁至接受/发布提交。

        不解密秘密、不调用外部服务。删除只变更入口元数据，接受不能在依赖删除
        提交后沿用先前读取；运行时仍须在每次实际调用前重新授权。
        """
        # 调用方可能已按内部主键持锁，最终复核必须沿用该键并刷新当前状态。
        # 再按公开 UID 唯一索引加锁会与公开删除的 UID→PRIMARY 路径形成反序死锁。
        current_profile = await AgentProfileAccess.require_by_id(
            self.session, profile.id, actor, lock=True
        )
        self.assert_mutable(current_profile)
        if not current_profile.enabled:
            raise DomainError("AGENT_DISABLED", "Agent 已停用", 409)
        revision = await self.revision(profile, revision_number)
        if not debug and not revision.published:
            raise DomainError("AGENT_NOT_PUBLISHED", "Agent 尚未发布", 409)
        if revision.published and revision.dependency_bindings is None:
            raise DomainError("AGENT_DEPENDENCIES_UNPINNED", "此修订尚未固定依赖，请保存新修订并发布后再使用。", 409)
        bindings = AgentDependencyBindings.model_validate(revision.dependency_bindings) if revision.dependency_bindings else None
        config = AgentConfigLoader.load(revision.config, revision.schema_version).config
        if external_bot:
            # 在解析内部资产之前收窄，避免技能、MCP 及策略标识进入应用任务快照。
            config.basic.default_policy_id = None
            config.skills = []
            config.tools = type(config.tools)()
            config.permissions = type(config.permissions)()
            config.execution.interrupt_tools = []
            config.memory.cross_thread = False
        self._validate_tools(config)
        if not config.model.connection_id or not config.model.model_id:
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "请先配置模型连接与模型标识")
        # 以稳定顺序锁定本次接受依赖，删除/修改不能在校验与接受提交之间穿插。
        asset_ids = sorted({config.model.connection_id, *config.mcp_ids, *config.tools.knowledge_base_ids,
            *(binding.skill_id for binding in config.skills if binding.enabled)})
        await self.session.execute(select(AgentAsset.id).where(AgentAsset.tenant_id == actor.tenant_id,
            AgentAsset.uid.in_([parse_public_uid(value) for value in asset_ids])).order_by(AgentAsset.id).with_for_update())
        await require_spaces(self.session, actor, config.tools.knowledge_base_ids)
        model = await self.assets.get(config.model.connection_id, AssetKinds.AGENT_MODELS, actor, lock=True)
        self.assets.assert_mutable(model)
        if not model.enabled:
            raise DomainError("ASSET_DISABLED", "模型连接已停用")
        model_revision = await self.assets.revision(model, bindings.model_revision if bindings else None)
        model_config = model_revision.config
        if config.model.model_id not in STRING_LIST_ADAPTER.validate_python(model_config["model_ids"]):
            raise DomainError("MODEL_NOT_ALLOWED", "模型未在连接中登记")
        ModelCatalog.require(model_config, config)
        PromptContractService.configuration(config)
        ModelRequestLimits.require(config, self.settings)
        default_policy_id = config.basic.default_policy_id
        if default_policy_id and not AgentPolicyAccess.permits(config, default_policy_id):
            raise DomainError("AGENT_RESOURCE_DENIED", "默认策略必须属于 Profile 策略权限", 403)
        required_policy_ids = set(config.permissions.policy_ids)
        if default_policy_id:
            required_policy_ids.add(default_policy_id)
        if required_policy_ids:
            # 批量按主键序锁定授权入口，避免逐策略查询及与删除交错。
            available = set(await self.session.scalars(select(Policy.uid).where(
                Policy.uid.in_([parse_public_uid(value) for value in required_policy_ids]), Policy.tenant_id == actor.tenant_id,
                Policy.deleted_at.is_(None)).order_by(Policy.id).with_for_update()))
            if available != required_policy_ids:
                raise DomainError("AGENT_RESOURCE_DENIED", "Agent 配置包含不可用资源", 403)
        if PolicyToolNames.CREATE in config.tools.builtin and config.permissions.policy_scope != "tenant":
            raise DomainError("AGENT_RESOURCE_DENIED", "新建策略工具需要明确授予当前租户策略维护范围", 403)
        list_scope = config.permissions.list_scope
        if "lists.create" in config.tools.builtin and list_scope.mode != "tenant":
            raise DomainError("AGENT_RESOURCE_DENIED", "新建名单工具需要明确授予当前租户名单范围", 403)
        if list_scope.mode == "selected" and list_scope.list_ids:
            await ListService(self.session, autocommit=False).validate_scope(tuple(list_scope.list_ids), actor)
        skill_scope = config.permissions.skill_scope
        if SkillToolNames.CREATE in config.tools.builtin and skill_scope.mode != "tenant":
            raise DomainError("AGENT_RESOURCE_DENIED", "新建 Skill 工具需要明确授予当前租户管理范围", 403)
        if skill_scope.mode == "selected" and skill_scope.skill_ids:
            available_skills = set(await self.session.scalars(select(AgentAsset.uid).where(
                AgentAsset.tenant_id == actor.tenant_id, AgentAsset.kind == AssetKinds.SKILL,
                AgentAsset.uid.in_([parse_public_uid(value) for value in skill_scope.skill_ids]),
                AgentAsset.deleted_at.is_(None)).order_by(AgentAsset.id).with_for_update()))
            if available_skills != set(skill_scope.skill_ids):
                raise DomainError("AGENT_RESOURCE_DENIED", "Skill 管理范围包含不可用资产", 403)
        for binding in config.tools.doris_connections:
            if binding.connection_id not in config.permissions.connection_ids:
                raise DomainError("AGENT_RESOURCE_DENIED", "Doris 绑定必须属于 Profile 连接权限", 403)
            connection = await ConnectionService(self.session, self.settings).snapshot(binding.connection_id, binding.revision, actor)
            grant = await self.session.scalar(select(DorisGrant).where(DorisGrant.tenant_id == actor.tenant_id,
                DorisGrant.connection_id == select(Connection.id).where(Connection.uid == parse_public_uid(binding.connection_id)).scalar_subquery(), DorisGrant.database_name == binding.database, DorisGrant.enabled.is_(True)))
            if (connection.kind != "doris" or connection.config.database != binding.database or grant is None
                    or not set(binding.tables).issubset(grant.tables)):
                raise DomainError("AGENT_RESOURCE_DENIED", "Doris 资源范围未由管理员授权", 403)
        if DatabaseToolNames.EXECUTE in config.tools.builtin and not config.tools.database_connections:
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "数据库执行工具需要显式账号连接绑定")
        for database_binding in config.tools.database_connections:
            if database_binding.connection_id not in config.permissions.connection_ids:
                raise DomainError("AGENT_RESOURCE_DENIED", "数据库绑定必须属于 Profile 连接权限", 403)
            connection = await ConnectionService(self.session, self.settings).snapshot(
                database_binding.connection_id, database_binding.revision, actor
            )
            if connection.kind not in {"sql", "doris"}:
                raise DomainError("AGENT_RESOURCE_DENIED", "连接不支持数据库账号执行", 403)
        skills: list[JsonObject] = []
        for skill_binding in config.skills:
            if skill_binding.enabled:
                skill = await self.assets.get(skill_binding.skill_id, AssetKinds.SKILL, actor, lock=True)
                self.assets.assert_mutable(skill)
                if not skill.enabled:
                    raise DomainError("ASSET_DISABLED", "Skill 已停用", 403)
                content = await self.assets.revision(skill, skill_binding.revision)
                skills.append({"id": skill.uid, "name": skill.name, "description": skill.description,
                               "revision": content.revision, "digest": content.digest, **content.config})
        SkillFileProjection.preview(SkillPresentationPlan.create(skills))
        mcps: list[JsonObject] = []
        for identifier in config.mcp_ids:
            asset = await self.assets.get(identifier, AssetKinds.MCP, actor, lock=True)
            self.assets.assert_mutable(asset)
            if not asset.enabled:
                raise DomainError("ASSET_DISABLED", "MCP 连接已停用")
            if bindings and identifier not in bindings.mcp_revisions:
                raise DomainError("AGENT_DEPENDENCIES_INVALID", "固定依赖缺少 MCP 修订，拒绝回退到最新版本", 409)
            asset_revision = await self.assets.revision(asset, bindings.mcp_revisions[identifier] if bindings else None)
            mcp_binding = next(item for item in config.tools.mcp_connections if item.connection_id == identifier)
            allowed = STRING_LIST_ADAPTER.validate_python(asset_revision.config["allowed_tools"])
            if not set(mcp_binding.allowed_tools).issubset(allowed):
                raise DomainError("MCP_TOOL_DENIED", "Agent MCP子集超出固定连接白名单", 403)
            mcps.append({"id": asset.uid, "revision": asset_revision.revision, **asset_revision.config})
        snapshot = JSON_OBJECT_ADAPTER.validate_python(
            {
                "profile_id": profile.uid,
                "profile_revision": revision_number,
                "config": config.model_dump(mode="json") if external_bot else revision.config,
                "model": {"id": model.uid, "revision": model_revision.revision, **model_config},
                "skills": skills,
                "mcps": mcps,
                "runtime_versions": {
                    name: version(name)
                    for name in ("deepagents", "langgraph", "langgraph-checkpoint-mysql")
                },
            }
        )
        check_size(snapshot, self.settings.payload_max_bytes)
        return snapshot

    @staticmethod
    def _execution_available(revision: AgentProfileRevision) -> bool:
        """只读目录核对列与JSON标记，损坏或旧格式不抛异常影响整页。"""
        return (revision.schema_version == revision.config.get("schema_version")
                and AgentConfigLoader.is_latest(revision.config))

    @staticmethod
    def _dependency_notice(revision: AgentProfileRevision) -> str | None:
        """历史配置缺清单不能宣传为已固定；提供明确升级路径。"""
        if not AgentConfigLoader.is_latest(revision.config):
            return "此开发配置已停用，只可查阅历史；请新建Agent配置。"
        if revision.published and revision.dependency_bindings is None:
            return "此修订尚未固定依赖，请保存新修订并发布后再使用。"
        return None

    @staticmethod
    def _validate_tools(config: AgentConfig) -> None:
        if not set(config.tools.builtin).issubset(BuiltinToolRegistry.names()):
            raise DomainError("AGENT_TOOL_DENIED", "工具目录包含未注册能力，Agent 不可自行批准规则", 403)
        bindings = [(binding.connection_id, binding.database) for binding in config.tools.doris_connections]
        if len(bindings) != len(set(bindings)):
            raise DomainError("AGENT_CONFIG_INVALID", "同一 Doris 数据库不能重复绑定")
        account_bindings = [binding.connection_id for binding in config.tools.database_connections]
        if len(account_bindings) != len(set(account_bindings)):
            raise DomainError("AGENT_CONFIG_INVALID", "同一数据库账号连接不能重复绑定")
