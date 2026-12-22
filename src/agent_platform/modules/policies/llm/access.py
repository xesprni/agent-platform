"""策略节点的可信运行授权；不借用或伪造 Agent Profile。"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.llm.assets import PolicyLlmAssets
from agent_platform.modules.policies.llm.contracts import LlmLimits, PolicyLlmConfig
from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility
from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle
from agent_platform.modules.runs.models import Run, RunSnapshot
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import digest
from agent_platform.shared.schemas import JsonObject


async def current_workflow_actor(
    database: Database, session: AsyncSession, claim: RunClaim, *, read_knowledge: bool = False
) -> Actor:
    """在节点实际取数前核验应用、租户及当前有效身份与受领权限交集。"""
    application_run = await ApplicationExecutionGuard(database).check(claim.context)
    identity = await session.scalar(select(Identity).where(
        Identity.uid == parse_public_uid(claim.context.actor_id),
        Identity.tenant_id == claim.context.tenant_id,
        Identity.enabled.is_(True),
    ))
    if identity is None:
        raise DomainError("IDENTITY_REVOKED", "运行身份已停用", 403)
    current = await AuthorizationReader(session).actor(identity)
    actor = current.model_copy(update={
        "permissions": current.permissions & claim.context.permissions,
        # 应用服务身份只有 execute/data.read。固定 Workflow 资源在节点配置中
        # 已被父运行接受，允许本次内部资源复核读取其元数据，但不改变持久身份
        # 或开放管理台的 READ 权限。
        "workflow_runtime_read": application_run,
    })
    actor.require(Permission.EXECUTE)
    if read_knowledge:
        # 已验证应用只能执行受领策略的固定知识库修订；无需获得管理台目录读取能力。
        actor.require(Permission.DATA_READ if application_run else Permission.READ)
    return actor


class PolicyNodeAccess:
    """由可信装配提供节点 ID；所有工具范围来自数据库固定包，不来自模型。"""

    uses_agent_context = False

    def __init__(self, database: Database, settings: Settings, claim: RunClaim, node_id: str) -> None:
        self.database, self.settings, self.claim, self.node_id = database, settings, claim, node_id
        bundle = PolicyBundle.model_validate(claim.bundle)
        node = next((item for item in bundle.graph.nodes if item.id == node_id and item.kind in {NodeKind.LLM, NodeKind.TOOL, NodeKind.AGENT, NodeKind.POLICY}), None)
        if node is None:
            raise DomainError("LLM_NODE_NOT_FIXED", "LLM 节点不在当前固定运行中", 409)
        if node.kind == NodeKind.TOOL and node.config.tool is not None:
            tool = node.config.tool
            self.config = PolicyLlmConfig(tools=tool.tools, permissions=tool.permissions,
                timeout_seconds=tool.timeout_seconds, max_tool_calls=1)
        elif node.kind == NodeKind.AGENT and node.config.agent is not None:
            self.config = PolicyLlmConfig(timeout_seconds=node.config.agent.timeout_seconds)
        elif node.kind == NodeKind.POLICY and node.config.policy is not None:
            self.config = PolicyLlmConfig(timeout_seconds=node.config.policy.timeout_seconds)
        elif node.config.llm is not None:
            self.config = node.config.llm
        else:
            raise DomainError("WORKFLOW_CONFIG_MISSING", "执行节点缺少固定配置", 409)
        # 只复验实际消费依赖，不让未选分支的无关资产触发外部准备。
        self.selection = bundle.model_copy(update={"model_bindings": {
            self.config.model_ref: bundle.model_bindings[self.config.model_ref]} if self.config.model_ref else {},
            "skill_bindings": {name: bundle.skill_bindings[name] for name in self.config.skills},
            "graph": bundle.graph.model_copy(update={"nodes": [node]})})
        self.node_deadline: datetime | None = None
        self.journal_prefix: str | None = None

    def fixed(self, claim: RunClaim) -> ToolConfiguration:
        """同一受领事实才可使用节点授权，返回副本以防调用侧扩大共享状态。"""
        if claim.internal_id != self.claim.internal_id or claim.bundle_digest != self.claim.bundle_digest:
            raise DomainError("LLM_CONTEXT_MISMATCH", "工具运行与固定节点不一致", 403)
        return ToolConfiguration(tools=self.config.tools.model_copy(deep=True), permissions=self.config.permissions.model_copy(deep=True))

    async def authorize(
        self, session: AsyncSession, claim: RunClaim, *, internal: bool = False
    ) -> Actor:
        """调用方已持有fence；应用授权在独立短读中核验，不占外部请求事务。

        固定 Profile、模型和策略的内部复核可以临时使用运行时读取标记。
        工具网关拿到的 Actor 默认清除该标记，避免应用服务身份借 Workflow
        读取能力访问管理台目录。
        """
        self.fixed(claim)
        actor = await current_workflow_actor(self.database, session, claim)
        await PolicyLlmAssets(session, self.settings).validate_bundle(self.selection, actor)
        for name in self.config.tools.builtin:
            PolicyToolEligibility.require(name)
        return actor if internal else actor.model_copy(update={"workflow_runtime_read": False})

    async def check(self) -> Actor:
        """独立步骤发送前复验，短事务退出后才可访问外部系统。"""
        async with self.database.sessions.begin() as session:
            await RunService.fenced(session, self.claim)
            return await self.authorize(session, self.claim, internal=True)

    async def model_secret(self) -> JsonObject:
        """每个实际请求重新解析当前密钥和固定端点，不跨请求缓存凭据。"""
        async with self.database.sessions.begin() as session:
            await RunService.fenced(session, self.claim)
            actor = await self.authorize(session, self.claim, internal=True)
            return await PolicyLlmAssets(session, self.settings).credential(
                self.selection.model_bindings[self.config.model_ref], self.config, actor)

    async def child_accepted(self, session: AsyncSession, claim: RunClaim, child: Run) -> None:
        """与父工具回执同事务限制调用链和期限，拒绝时子run也整体回滚。"""
        current = await RunService.fenced(session, claim)
        seen: set[int] = set()
        policies: set[int] = set()
        for _ in range(LlmLimits.CHILD_DEPTH):
            if current.id in seen:
                raise DomainError("LLM_CHILD_CYCLE", "子运行调用链存在循环", 409)
            seen.add(current.id)
            if len(seen) >= LlmLimits.CHILD_DEPTH:
                raise InputRejectedError("LLM_CHILD_DEPTH", "策略子调用层数超过上限")
            if current.policy_id is not None:
                policies.add(current.policy_id)
            if child.policy_id is not None and child.policy_id in policies:
                raise InputRejectedError("LLM_CHILD_CYCLE", "不能在策略调用链中再次执行相同策略")
            # 子运行接受时已在同一事务写入 source_run_id。沿规范化内部键
            # 追溯父关系，避免对 AgentToolReceipt.result JSON 做全表扫描。
            if current.source_run_id is None:
                break
            parent = await session.scalar(
                select(Run).where(
                    Run.id == current.source_run_id,
                    Run.tenant_id == claim.context.tenant_id,
                )
            )
            if parent is None:
                raise InputRejectedError("LLM_CHILD_CONTEXT_MISSING", "子运行父关系不可用", 409)
            current = parent
        else:
            raise InputRejectedError("LLM_CHILD_DEPTH", "策略子调用层数超过上限")
        deadlines = [value for value in (claim.context.deadline, self.node_deadline, aware(child.deadline) if child.deadline else None) if value is not None]
        if deadlines:
            child.deadline = min(deadlines)
        # 为子节点预留其完整上界；未知调用不退款，防止嵌套把父级预算重新计零。
        if self.journal_prefix is None:
            raise DomainError("LLM_CHILD_CONTEXT_MISSING", "子调用缺少节点预算归属", 409)
        child_bundle = PolicyBundle.model_validate(child.bundle)
        configs: list[PolicyLlmConfig] = [node.config.llm for node in child_bundle.graph.nodes if node.config.llm is not None and child.kind != "REPLAY"]
        allocation: JsonObject = {"model_calls": sum(item.max_model_calls for item in configs),
            "tool_calls": sum(item.max_tool_calls for item in configs), "tokens": sum(item.max_tokens for item in configs)}
        from agent_platform.modules.runs.llm_journal import DbLlmJournal

        await DbLlmJournal.reserve_child(session, claim, self.journal_prefix, self.config, child.uid, allocation)
        session.add(RunSnapshot(run_id=child.id, snapshot_key="llm:parent", attempt=0,
            payload={"parent_run_id": claim.run_id, "parent_node_id": self.node_id,
                "allocation": allocation, "digest": digest(allocation)}))
