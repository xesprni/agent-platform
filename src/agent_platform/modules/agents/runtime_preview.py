"""v4 显式迁移/配置预览：呈现固定技能目录和依赖问题，不调用模型或远端。"""

from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.agent_runtime.skill_files import SkillFileProjection
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentDependencyBindings,
    RuntimePreviewCommand,
)
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.agents.tools.registry import BuiltinToolRegistry
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, STRING_LIST_ADAPTER


class AgentRuntimePreviewService:
    """只读取声明版本；历史发布清单缺失时报告问题，不伪造已固定 MCP 修订。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.profiles = AgentProfileService(session, settings)
        self.assets = AgentAssetService(session, settings)
        self.connections = ConnectionService(session, settings)

    async def preview(
        self, profile_id: str, command: RuntimePreviewCommand, actor: Actor
    ) -> JsonObject:
        """返回目录与结构化问题，不在预览过程中创建修订、凭据或外部会话。"""
        actor.require(Permission.EDIT)
        profile = await self.profiles.get(profile_id, actor)
        self.profiles.assert_mutable(profile)
        if profile.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "编辑上下文已变化，请重新读取后预览", 409)
        config = command.config
        revision = await self.profiles.revision(profile, command.expected_revision)
        manifest = (
            AgentDependencyBindings.model_validate(revision.dependency_bindings)
            if revision.dependency_bindings
            else None
        )
        issues: list[JsonObject] = []
        skills: list[JsonObject] = []
        snapshots: list[JsonObject] = []
        for binding in config.skills:
            if not binding.enabled:
                continue
            try:
                asset = await self.assets.get(binding.skill_id, AssetKinds.SKILL, actor)
                selected = await self.assets.revision(asset, binding.revision)
                snapshot: JsonObject = {"id": asset.uid, **selected.config}
                snapshots.append(snapshot)
                item = SkillPresentationPlan.create([snapshot]).skills[0]
                skills.append(
                    {
                        "skill_id": asset.uid,
                        "revision": selected.revision,
                        "digest": selected.digest,
                        "runtime_name": item.runtime_name,
                        "source": item.source,
                        "path": item.path,
                        "enabled": asset.enabled,
                    }
                )
                if not asset.enabled:
                    issues.append(
                        {
                            "resource_id": asset.uid,
                            "code": "ASSET_DISABLED",
                            "message": "Skill 已停用",
                        }
                    )
            except DomainError as error:
                issues.append(
                    {"resource_id": binding.skill_id, "code": error.code, "message": error.message}
                )
        skill_budget: JsonObject | None = None
        try:
            skill_budget = SkillFileProjection.preview(SkillPresentationPlan.create(snapshots)).to_json()
            check_size({"config": config.model_dump(mode="json"), "skills": snapshots}, self.profiles.settings.payload_max_bytes)
        except DomainError as error:
            issues.append({"resource_id": profile_id, "code": error.code, "message": error.message})
        mcps: list[JsonObject] = []
        for mcp_binding in config.tools.mcp_connections:
            try:
                if revision.published and manifest is None:
                    raise DomainError(
                        "AGENT_DEPENDENCIES_UNPINNED",
                        "历史发布版本缺少固定依赖清单，请明确重新选择资源",
                        409,
                    )
                asset = await self.assets.get(mcp_binding.connection_id, AssetKinds.MCP, actor)
                pinned = manifest.mcp_revisions.get(asset.uid) if manifest else None
                selected = await self.assets.revision(asset, pinned)
                allowed = STRING_LIST_ADAPTER.validate_python(selected.config["allowed_tools"])
                if not set(mcp_binding.allowed_tools).issubset(allowed):
                    raise DomainError("MCP_TOOL_DENIED", "选择的工具超出该连接修订白名单", 403)
                mcps.append(
                    JSON_OBJECT_ADAPTER.validate_python(
                        {
                            "connection_id": asset.uid,
                            "revision": selected.revision,
                            "digest": selected.digest,
                            "selection_source": "fixed_manifest" if pinned else "draft_current",
                            "allowed_tools": mcp_binding.allowed_tools,
                            "registered_tools": allowed,
                            "timeout_seconds": mcp_binding.timeout_seconds,
                            "enabled": asset.enabled,
                        }
                    )
                )
                if not asset.enabled:
                    issues.append(
                        {
                            "resource_id": asset.uid,
                            "code": "ASSET_DISABLED",
                            "message": "MCP 连接已停用",
                        }
                    )
            except DomainError as error:
                issues.append(
                    {
                        "resource_id": mcp_binding.connection_id,
                        "code": error.code,
                        "message": error.message,
                    }
                )
        forced = [
            name
            for name in config.tools.builtin
            if BuiltinToolRegistry.require(name).forced_interrupt
        ]
        databases: list[JsonObject] = []
        for database_binding in config.tools.database_connections:
            try:
                if database_binding.connection_id not in config.permissions.connection_ids:
                    raise DomainError("AGENT_RESOURCE_DENIED", "数据库绑定必须属于 Profile 连接权限", 403)
                connection = await self.connections.snapshot(
                    database_binding.connection_id, database_binding.revision, actor
                )
                if connection.kind not in {"sql", "doris"}:
                    raise DomainError("AGENT_RESOURCE_DENIED", "连接不支持数据库账号执行", 403)
                databases.append(
                    {
                        **database_binding.model_dump(mode="json"),
                        "kind": connection.kind,
                        "default_database": connection.config.database,
                    }
                )
            except DomainError as error:
                issues.append(
                    {"resource_id": database_binding.connection_id, "code": error.code, "message": error.message}
                )
        return JSON_OBJECT_ADAPTER.validate_python(
            {
                "profile_id": profile_id,
                "revision": profile.revision,
                "schema_version": 4,
                "skills": skills,
                "skill_budget": skill_budget,
                "default_mcp": self.profiles.settings.default_mcp_name,
                "mcp_connections": mcps,
                "database_connections": databases,
                "issues": issues,
                "workspace": config.workspace.model_dump(mode="json") if config.workspace else None,
                "memory": {
                    "context_scope": "thread" if config.memory.enabled else "run",
                    "cross_thread": config.memory.cross_thread,
                    "experience_namespace": "v4",
                    "imports_legacy_experience": False,
                    "retention_days": config.memory.retention_days,
                },
                "interrupts": {
                    "forced_builtin": forced,
                    "all_mcp_forced": True,
                    "additional_builtin": sorted(config.extra_interrupt_tools),
                },
                "notice": "预览不会固定新依赖或发布；保存后仍须通过发布校验。",
            }
        )
