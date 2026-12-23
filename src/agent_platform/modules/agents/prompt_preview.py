"""提示词纯预览用例：复用正式校验与渲染，不调用模型或写入运行状态。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.prompt_contract import PromptContractService, PromptInput
from agent_platform.modules.agents.prompt_renderer import PromptContext, PromptRenderer
from agent_platform.modules.agents.schemas import (
    AgentPolicyContext,
    PromptPreviewCommand,
)
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class PromptPreviewService:
    """预览也遵守 Profile live权限、会话归属和策略范围，不接受伪造身份。"""

    def __init__(self, session: AsyncSession, settings: Settings, database: Database) -> None:
        self.session, self.settings, self.database = session, settings, database

    async def preview(self, profile_id: str, command: PromptPreviewCommand, actor: Actor) -> JsonObject:
        """缺 thread 时明确使用 preview 占位；所有 schema/模板均用正式校验器。"""
        actor.require(Permission.EDIT)
        profile = await AgentProfileService(self.session, self.settings).get(profile_id, actor)
        AgentProfileService.assert_mutable(profile)
        if profile.revision != command.expected_revision:
            raise DomainError("REVISION_CONFLICT", "配置已更新，请刷新预览上下文", 409)
        policy_context = command.policy_context
        if command.thread_id:
            thread = await ConversationService.thread(self.session, command.thread_id, actor)
            if thread.profile_id != profile.id:
                raise DomainError("THREAD_NOT_FOUND", "会话不存在", 404)
            stored = AgentPolicyContext.model_validate(thread.policy_context) if thread.policy_context else (
                AgentPolicyContext(policy_id=await self.session.scalar(select(Policy.uid).where(Policy.id == thread.policy_id))) if thread.policy_id else None)
            if policy_context and (stored is None or (policy_context.policy_id, policy_context.change_id) != (stored.policy_id, stored.change_id)):
                raise DomainError("POLICY_CONTEXT_MISMATCH", "预览上下文不属于所选会话", 409)
            policy_context = policy_context or stored
        elif policy_context is None and command.config.basic and command.config.basic.default_policy_id:
            policy_context = AgentPolicyContext(policy_id=command.config.basic.default_policy_id)
        await ConversationService(self.database, self.settings).validate_policy_context(self.session, policy_context, command.config, actor)
        PromptContractService.configuration(command.config)
        context = PromptContext(thread_id=command.thread_id or "preview",
            policy_id=policy_context.policy_id if policy_context else None,
            scenario=command.config.basic.scenario if command.config.basic else "general")
        value = PromptInput(content=command.sample.content, structured_input=command.sample.structured_input)
        PromptContractService.input(command.config, value)
        return JSON_OBJECT_ADAPTER.validate_python({"protocol_version": command.config.prompt.protocol_version,
                "input_mode": command.config.prompt.input_mode,
                "rendered_task": PromptRenderer.task(command.config, value, context),
                "example_messages": PromptRenderer.examples(command.config, context),
                "context_is_preview": command.thread_id is None})
