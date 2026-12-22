"""Profile 复制和启停：行锁/CAS 与已有编辑串行，原始版本事实不经 DTO 重写。"""

from copy import deepcopy

from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.management_schemas import (
    CopyAgentCommand,
    DeleteAgentCommand,
    SetAgentEnabledCommand,
)
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


class AgentManagementService:
    """复制只保留配置及依赖引用；资产凭据、历史、发布事实不属于复制内容。"""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.profiles = AgentProfileService(session, settings)

    @staticmethod
    def _clone(
        source: AgentProfileRevision, profile_id: int, revision: int, actor: Actor
    ) -> AgentProfileRevision:
        raw, bindings = deepcopy(source.config), deepcopy(source.dependency_bindings)
        identity = digest(
            raw if bindings is None else {"config": raw, "dependency_bindings": bindings}
        )
        return AgentProfileRevision(
            profile_id=profile_id,
            revision=revision,
            schema_version=source.schema_version,
            config=raw,
            dependency_bindings=bindings,
            digest=identity,
            published=False,
            creator_id=actor.internal_id,
        )

    async def copy(self, profile_id: str, command: CopyAgentCommand, actor: Actor) -> JsonObject:
        """读取明确来源并核对摘要，创建默认私有/停用/未发布的新 Profile；不是幂等 POST。"""
        actor.require(Permission.EDIT)
        source = await self.profiles.get(profile_id, actor, lock=True)
        self.profiles.assert_mutable(source)
        revision = await self.profiles.revision(source, command.source_revision)
        AgentConfigLoader.load(revision.config, revision.schema_version)
        if revision.digest != command.expected_source_digest:
            raise DomainError("AGENT_SOURCE_DIGEST_CONFLICT", "来源修订摘要已变化，请重新核对", 409)
        profile = AgentProfile(
            uid=new_id(),
            tenant_id=actor.tenant_id,
            owner_id=actor.internal_id,
            name=command.name,
            description=source.description,
            visibility=command.visibility,
            enabled=False,
            revision=1,
            active_revision=None,
        )
        self.session.add(profile)
        await self.session.flush()
        self.session.add(self._clone(revision, profile.id, 1, actor))
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="agent.copy",
                resource_id=profile.uid,
                payload={
                    "source_profile_id": source.uid,
                    "source_revision": revision.revision,
                    "source_digest": revision.digest,
                },
            ),
        )
        await self.session.commit()
        return await self.profiles.describe(profile)

    async def set_enabled(
        self, profile_id: str, command: SetAgentEnabledCommand, actor: Actor
    ) -> JsonObject:
        """改变状态产生 raw clone 修订，active 指针不变；相同状态仅在CAS匹配时无副作用返回。"""
        actor.require(Permission.EDIT)
        profile = await self.profiles.get(profile_id, actor, lock=True)
        self.profiles.assert_mutable(profile)
        if profile.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "Agent 配置已被修改，请刷新", 409)
        source = await self.profiles.revision(profile, profile.revision)
        if command.enabled:
            AgentConfigLoader.load(source.config, source.schema_version)
        if profile.enabled == command.enabled:
            result = await self.profiles.describe(profile)
            await self.session.commit()
            return result
        previous = profile.enabled
        profile.enabled = command.enabled
        profile.revision += 1
        self.session.add(self._clone(source, profile.id, profile.revision, actor))
        record_audit(
            self.session,
            actor,
            AuditEvent(
                action="agent.enabled",
                resource_id=profile.uid,
                payload={
                    "previous_enabled": previous,
                    "enabled": profile.enabled,
                    "revision": profile.revision,
                    "active_revision": profile.active_revision,
                    "reason": command.reason,
                },
            ),
        )
        await self.session.commit()
        return await self.profiles.describe(profile)

    async def delete(self, profile_id: str, command: DeleteAgentCommand, actor: Actor) -> JsonObject:
        """软删除只撤销live启用元数据，不篡改版本、活动运行、writer或SDK历史。"""
        actor.require(Permission.EDIT)
        profile = await self.profiles.get(profile_id, actor, lock=True)
        if profile.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "Agent 已被修改，请刷新后重新确认", 409)
        if profile.deleted_at is None:
            profile.deleted_at = utcnow()
            profile.enabled = False
            record_audit(self.session, actor, AuditEvent(action="agent.delete", resource_id=profile.uid,
                payload={"revision": profile.revision, "active_revision": profile.active_revision,
                         "reason": command.reason}))
        await self.session.commit()
        return await self.profiles.describe(profile)
