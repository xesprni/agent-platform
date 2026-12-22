"""工具可信执行入口：Agent保留原Profile验证，策略节点注入独立授权适配。"""
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, aware
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolBindings, ToolConfiguration
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


def tool_configuration(config: AgentConfig | ToolConfiguration) -> ToolConfiguration:
    """复制最小投影；调用方收权不能污染接受时配置或附带模型/身份。"""
    return ToolConfiguration(
        tools=ToolBindings(builtin=list(config.tools.builtin),
            doris_connections=[item.model_copy(deep=True) for item in config.tools.doris_connections],
            database_connections=[item.model_copy(deep=True) for item in config.tools.database_connections]),
        permissions=config.permissions.model_copy(deep=True),
    )


class ToolExecutionAccess(Protocol):
    """由装配层注入的可信授权能力，不接受工具参数决定授权实现。"""

    @property
    def uses_agent_context(self) -> bool:
        """只有真实Agent接受流程才把policy_context视为可信会话选择。"""
        ...

    def fixed(self, claim: RunClaim) -> ToolConfiguration:
        """读取当前运行固定工具范围，返回可独立收紧的副本。"""
        ...

    async def authorize(self, session: AsyncSession, claim: RunClaim) -> Actor:
        """调用方已持有run fence；复验当前身份及对应业务归属。"""
        ...


    async def child_accepted(self, session: AsyncSession, claim: RunClaim, child: Run) -> None:
        """子运行接受后、事务提交前校验调用链并收紧预算；不得执行外部I/O。"""
        ...


class AgentToolAccess:
    """默认适配始终验证真实Agent线程和Profile，不为普通run放行。"""

    uses_agent_context = True

    def __init__(self, database: Database | None = None) -> None:
        self.database = database

    def fixed(self, claim: RunClaim) -> ToolConfiguration:
        return tool_configuration(AgentConfigLoader.load(claim.bundle.get("config")).config)

    async def authorize(self, session: AsyncSession, claim: RunClaim) -> Actor:
        actor = await AgentProfileAccess.require_run(session, claim, database=self.database)
        # 运行时标记只用于固定 Profile/资产复核，不能随工具 Actor 进入
        # rules.list、history 等管理台目录读取入口。
        return actor.model_copy(update={"workflow_runtime_read": False})


    async def child_accepted(self, session: AsyncSession, claim: RunClaim, child: Run) -> None:
        """在同一接受事务固定 Agent 子运行的父链、模式和截止时间。

        ``rules.simulate`` 和 ``history.replay`` both create a child before
        doing external work.  The source relation is therefore the only
        trustworthy way to enforce recursion limits.  Reject a detached child,
        a cross-tenant child, a mode escalation, or a child whose deadline is
        wider than its parent.  The parent fence also re-checks application
        revocation before the child is committed.
        """
        parent = await RunService.fenced(session, claim)
        if child.tenant_id != claim.context.tenant_id:
            raise DomainError("AGENT_CHILD_CONTEXT_MISSING", "子运行租户不一致", 403)
        if child.source_run_id != parent.id:
            raise DomainError("AGENT_CHILD_CONTEXT_MISSING", "子运行缺少可信父关系", 409)
        if child.kind not in {"SIMULATION", "REPLAY"} or child.mode not in {
            "AGENT_SIMULATION",
            "AGENT_REPLAY",
        }:
            raise DomainError("AGENT_CHILD_MODE_INVALID", "Agent 子运行模式无效", 409)

        # The persisted parent deadline is authoritative.  A claim deadline is
        # retained as a second bound for older rows where the run deadline is
        # absent, and a child can only be shortened, never extended.
        deadlines = [
            value
            for value in (
                aware(parent.deadline) if parent.deadline else None,
                aware(claim.context.deadline) if claim.context.deadline else None,
                aware(child.deadline) if child.deadline else None,
            )
            if value is not None
        ]
        if deadlines:
            child.deadline = min(deadlines)

        # Walk the normalized source_run_id chain.  This replaces the old
        # receipt JSON scan and catches both policy self-cycles and depth overrun
        # before the child becomes dispatchable.
        max_depth = 4
        seen: set[int] = {child.id, parent.id}
        policy_ids: set[int] = set()
        if child.policy_id is not None:
            policy_ids.add(child.policy_id)
        current = parent
        depth = 1
        while current.source_run_id is not None:
            if depth >= max_depth:
                raise DomainError("AGENT_CHILD_DEPTH", "Agent 子调用层数超过上限", 409)
            ancestor = await session.scalar(
                select(Run).where(
                    Run.id == current.source_run_id,
                    Run.tenant_id == claim.context.tenant_id,
                )
            )
            if ancestor is None or ancestor.id in seen:
                raise DomainError("AGENT_CHILD_CYCLE", "Agent 子运行调用链存在循环", 409)
            seen.add(ancestor.id)
            if ancestor.policy_id is not None:
                if ancestor.policy_id in policy_ids:
                    raise DomainError("AGENT_CHILD_CYCLE", "Agent 子运行重复调用同一策略", 409)
                policy_ids.add(ancestor.policy_id)
            current = ancestor
            depth += 1
