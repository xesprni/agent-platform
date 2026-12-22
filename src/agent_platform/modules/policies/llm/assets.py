"""模型/Skill 固定依赖核验；公开快照与当前存活状态分别验证。"""

from pydantic import TypeAdapter
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.model_catalog import ModelCatalog
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.llm.contracts import (
    PolicyAssetBinding,
    PolicyLlmConfig,
    PolicyLlmDependencies,
)
from agent_platform.modules.policies.llm.validation import model_requirements, validate_asset_digest
from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject


class PolicyLlmAssets:
    """每次调用只持有短会话；既有资产服务仍是秘密解析的唯一入口。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session, self.settings = session, settings

    async def validate_bundle(self, bundle: PolicyBundle, actor: Actor) -> None:
        """一次有界联表读取全部固定修订，避免逐绑定查询；绝不信任自报摘要。"""
        from agent_platform.modules.agents.profiles import AgentProfileService
        from agent_platform.modules.changes.rollout import PolicyTrafficService
        from agent_platform.modules.changes.service import RuleService
        from agent_platform.modules.policies.models import PolicyVersion
        for node in bundle.graph.nodes:
            if node.kind == NodeKind.AGENT and node.config.agent is not None:
                config = node.config.agent
                profiles = AgentProfileService(self.session, self.settings)
                profile = await profiles.get(config.profile_id, actor)
                await profiles.snapshot(profile, config.revision, actor)
            if node.kind == NodeKind.POLICY and node.config.policy is not None:
                reference = node.config.policy
                policy = await RuleService(self.session, self.settings, autocommit=False).require_policy(reference.policy_id, actor)
                version = await self.session.scalar(select(PolicyVersion).where(
                    PolicyVersion.policy_id == policy.id, PolicyVersion.tenant_id == actor.tenant_id,
                    PolicyVersion.version == reference.version))
                if version is None:
                    raise DomainError("VERSION_NOT_PUBLISHED", "Workflow 引用的策略版本未发布", 409)
                await PolicyTrafficService(self.session).require_full_release(policy, reference.version)
        await self.validate_dependencies(PolicyLlmDependencies(model_bindings=bundle.model_bindings,
            skill_bindings=bundle.skill_bindings, configs=tuple(node.config.llm for node in bundle.graph.nodes
                if node.kind == NodeKind.LLM and node.config.llm is not None)), actor)

    async def validate_dependencies(self, bundle: PolicyLlmDependencies, actor: Actor) -> None:
        """验证窄依赖投影；空依赖不影响既有非LLM草稿，也不强制补齐图结构。"""
        bindings = [(AssetKinds.MODEL, binding) for binding in bundle.model_bindings.values()]
        bindings += [(AssetKinds.SKILL, binding) for binding in bundle.skill_bindings.values()]
        if not bindings:
            return
        actor.require(Permission.READ)
        keys = [(parse_public_uid(binding.asset_id), binding.revision) for _, binding in bindings]
        rows = (await self.session.execute(select(AgentAsset, AgentAssetRevision).join(
            AgentAssetRevision, AgentAssetRevision.asset_id == AgentAsset.id,
        ).where(AgentAsset.tenant_id == actor.tenant_id,
            tuple_(AgentAsset.uid, AgentAssetRevision.revision).in_(keys)))).all()
        found = {(asset.uid, revision.revision): (asset, revision) for asset, revision in rows}
        for kind, binding in bindings:
            validate_asset_digest(binding)
            pair = found.get((binding.asset_id, binding.revision))
            if pair is None or pair[0].kind != kind:
                raise DomainError("LLM_ASSET_NOT_FOUND", "模型或 Skill 的固定修订不可用", 404)
            asset, revision = pair
            AgentAssetService.assert_mutable(asset)
            if not asset.enabled:
                raise DomainError("ASSET_DISABLED", "模型或 Skill 已停用", 403)
            if revision.digest != binding.digest or revision.config != binding.config:
                raise DomainError("LLM_ASSET_SNAPSHOT_MISMATCH", "固定模型或 Skill 与真实修订不一致", 409)
        current_models = (await self.session.execute(select(AgentAsset.uid, AgentAssetRevision.config).join(
            AgentAssetRevision, (AgentAssetRevision.asset_id == AgentAsset.id) & (AgentAssetRevision.revision == AgentAsset.revision)
        ).where(AgentAsset.tenant_id == actor.tenant_id, AgentAsset.kind == AssetKinds.MODEL,
            AgentAsset.uid.in_([parse_public_uid(binding.asset_id) for binding in bundle.model_bindings.values()])))).all() if bundle.model_bindings else []
        current_by_id = {uid: config for uid, config in current_models}
        for config in bundle.configs:
            model_binding = bundle.model_bindings.get(config.model_ref)
            if model_binding is None or not config.model_id:
                continue  # 未完成草稿由 Compiler 给出明确配置错误。
            self.require_current(model_binding, config, current_by_id.get(model_binding.asset_id))

    @staticmethod
    def require_current(binding: PolicyAssetBinding, config: PolicyLlmConfig, current: JsonObject | None) -> None:
        """新凭据不得发送到旧端点，固定能力与当前能力必须同时允许。"""
        if current is None:
            raise DomainError("LLM_ASSET_NOT_FOUND", "模型连接当前修订不可用", 404)
        if any(binding.config.get(key) != current.get(key) for key in ("provider", "base_url")):
            raise DomainError("ASSET_ENDPOINT_CHANGED", "模型连接端点已变化，请重新选择修订", 409)
        if config.model_id not in TypeAdapter(list[str]).validate_python(current.get("model_ids", [])):
            raise DomainError("ASSET_CAPABILITY_REVOKED", "模型已从当前连接撤销", 403)
        requirements = model_requirements(config)
        ModelCatalog.require_capabilities(binding.config, requirements)
        try:
            ModelCatalog.require_capabilities(current, requirements)
        except DomainError as error:
            raise DomainError("ASSET_CAPABILITY_REVOKED", "模型当前修订已撤销节点所需能力", 403) from error

    async def credential(self, binding: PolicyAssetBinding, config: PolicyLlmConfig, actor: Actor) -> JsonObject:
        """调用前核验端点和能力后，复用服务端凭据解析；返回值不可持久化。"""
        assets = AgentAssetService(self.session, self.settings, autocommit=False)
        asset = await assets.get(binding.asset_id, AssetKinds.MODEL, actor)
        current = await assets.revision(asset)
        self.require_current(binding, config, current.config)
        return await assets.credential(binding.asset_id, AssetKinds.MODEL, actor, capability=config.model_id)
