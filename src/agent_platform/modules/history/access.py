"""Agent 历史范围解析：只采信固定 Profile、会话和真实计划触发关系。"""

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import aware
from agent_platform.modules.agents.schemas import AgentConfig, AgentPolicyContext
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.history.contracts import HistoryAccessScope, HistoryInterval
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.shared.contracts import DomainError


class AgentHistoryAccess:
    """调用方先取得有效父 fence 和实时身份；本类不扩大任何固定资源授权。"""

    @staticmethod
    async def scope(
        session: AsyncSession, claim: RunClaim, config: AgentConfig | ToolConfiguration, actor: Actor,
        *, use_agent_context: bool = True,
    ) -> HistoryAccessScope:
        """分析窗口来自已接受 Trigger，计划暂停或后续修订不能撤销既有窗口。"""
        policies = frozenset(config.permissions.policy_ids)
        raw_context = claim.inputs.get("policy_context") if use_agent_context else None
        if raw_context:
            context = AgentPolicyContext.model_validate(raw_context)
            policies &= frozenset({context.policy_id})
        window = None
        if use_agent_context and claim.mode == "ANALYSIS":
            rows = (
                await session.execute(
                    select(ScheduleTrigger, Schedule)
                    .join(Schedule, Schedule.id == ScheduleTrigger.schedule_id)
                    .join(Run, Run.id == ScheduleTrigger.run_id)
                    .where(
                        Run.id == claim.internal_id,
                        Run.tenant_id == actor.tenant_id,
                        Run.actor_id == actor.internal_id,
                        Run.kind == "AGENT",
                        Run.mode == "ANALYSIS",
                        Schedule.tenant_id == actor.tenant_id,
                        Schedule.service_identity_id == actor.internal_id,
                        ScheduleTrigger.status == "ACCEPTED",
                        ScheduleTrigger.revision > 0,
                        ScheduleTrigger.revision <= Schedule.revision,
                    )
                    .limit(2)
                )
            ).all()
            if len(rows) != 1:
                raise DomainError(
                    "HISTORY_TRIGGER_REQUIRED", "分析运行缺少唯一有效的真实触发关联", 403
                )
            trigger, schedule = rows[0]
            try:
                window = HistoryInterval(
                    start=aware(trigger.window_start), end=aware(trigger.window_end)
                )
                fixed = claim.inputs.get("schedule_context")
                if fixed is not None and (
                    not isinstance(fixed, dict)
                    or fixed.get("schedule_id") != schedule.uid
                    or fixed.get("schedule_revision") != trigger.revision
                    or HistoryInterval.model_validate(
                        {"start": fixed.get("window_start"), "end": fixed.get("window_end")}
                    )
                    != window
                ):
                    raise ValueError("固定调度上下文不匹配")
            except (ValueError, ValidationError) as error:
                raise DomainError(
                    "HISTORY_TRIGGER_INVALID", "固定分析窗口与真实触发不一致", 403
                ) from error
        return HistoryAccessScope(policy_ids=policies, window=window)
