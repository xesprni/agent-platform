"""Agent 模拟的数据边界：只复用人工发布的数据操作，Doris 还核验实时库表列权限。"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlglot import exp

from agent_platform.adapters.connectors.sql import validate_read_query
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.schemas import ListResourceScope
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import DorisLimits, DorisToolContext
from agent_platform.modules.connections.doris_sql import DorisSQLPolicy
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle
from agent_platform.shared.contracts import DomainError, InputRejectedError


@dataclass(frozen=True, kw_only=True)
class SimulationAccessTarget:
    """固定候选/子运行与其已发布基线，不接收模型声明的审核标志。"""

    policy_id: str
    base_version: int | None
    bundle: PolicyBundle


class AgentSimulationAccess:
    """SQL/HTTP/Doris 查询变更需要人工批准；不能用规则草稿把模拟变成任意取数器。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.authorizer = DorisAuthorizer(database, settings)
        self.sql_policy = DorisSQLPolicy()

    async def revalidate(
        self, session: AsyncSession, target: SimulationAccessTarget, context: DorisToolContext,
        *, list_scope: ListResourceScope | None = None,
    ) -> None:
        """已有模拟回执或执行后复验失败不得宣称未派发，必须停止并保留原事实。"""
        try:
            await self.validate(session, target, context, list_scope=list_scope)
        except InputRejectedError as error:
            raise DomainError(error.code, "已接受模拟的固定前置条件复验失败，请核验原运行，不得重发", error.status_code) from error

    async def validate(
        self, session: AsyncSession, target: SimulationAccessTarget, context: DorisToolContext,
        *, list_scope: ListResourceScope | None = None,
    ) -> None:
        """首次新调用的固定操作预检，不访问数据源；已有回执或派发后必须调用revalidate。"""
        bundle = target.bundle
        if bundle.list_bindings and (
            list_scope is None
            or any(not list_scope.permits(binding.list_id) for binding in bundle.list_bindings.values())
        ):
            raise DomainError(
                "LIST_SCOPE_FORBIDDEN", "模拟名单超出当前 Agent Profile 的授权范围", 403
            )
        llm_nodes = [node for node in bundle.graph.nodes if node.kind == NodeKind.LLM]
        knowledge_nodes = {
            node.id: node.config.knowledge for node in bundle.graph.nodes
            if node.kind == NodeKind.KNOWLEDGE
        }
        workflow_nodes = {
            kind: [node for node in bundle.graph.nodes if node.kind == kind]
            for kind in (NodeKind.TOOL, NodeKind.AGENT, NodeKind.POLICY)
        }
        if (
            not bundle.operations
            and not llm_nodes
            and not knowledge_nodes
            and not any(workflow_nodes.values())
        ):
            return
        version = await session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.tenant_id == context.execution.tenant_id,
                PolicyVersion.policy_id == select(Policy.id).where(Policy.uid == parse_public_uid(target.policy_id), Policy.tenant_id == context.execution.tenant_id).scalar_subquery(),
                PolicyVersion.version == target.base_version,
            )
        )
        if version is None and knowledge_nodes:
            raise InputRejectedError(
                "SIMULATION_KNOWLEDGE_NOT_APPROVED", "知识库检索节点需要已发布的知识库引用", 403,
            )
        if version is None and workflow_nodes[NodeKind.TOOL]:
            raise InputRejectedError(
                "SIMULATION_TOOL_NOT_APPROVED", "工具节点必须已有人工发布基线", 403,
                correction="本次未启动模拟；工具选择、参数绑定和输出契约须先由人工发布，不得自动放行。",
            )
        if version is None and workflow_nodes[NodeKind.AGENT]:
            raise InputRejectedError(
                "SIMULATION_AGENT_NOT_APPROVED", "Agent 节点必须已有人工发布基线", 403,
                correction="本次未启动模拟；Agent Profile 修订及任务绑定须先由人工发布，不得自动放行。",
            )
        if version is None and workflow_nodes[NodeKind.POLICY]:
            raise InputRejectedError(
                "SIMULATION_POLICY_NOT_APPROVED", "策略节点必须已有人工发布基线", 403,
                correction="本次未启动模拟；策略引用版本须先由人工发布，不得自动放行。",
            )
        if version is None and llm_nodes:
            raise InputRejectedError(
                "SIMULATION_LLM_NOT_APPROVED", "模型节点必须已有人工发布基线", 403,
                correction="本次未启动模拟；新建或改动模型、工具和Skill配置应先由人工验证，不得自动发布绕过治理。",
            )
        if version is None:
            raise InputRejectedError(
                "SIMULATION_OPERATION_NOT_APPROVED", "Agent 模拟的数据操作必须已有人工发布基线", 403,
                correction="本次未启动模拟；可继续静态检查并向用户说明尚需人工验证。不得自动发布、批准或绕过审核。",
            )
        approved = PolicyBundle.model_validate(version.bundle)
        if knowledge_nodes:
            approved_knowledge = {
                node.id: node.config.knowledge for node in approved.graph.nodes
                if node.kind == NodeKind.KNOWLEDGE
            }
            if any(approved_knowledge.get(key) != ref for key, ref in knowledge_nodes.items()):
                raise InputRejectedError(
                    "SIMULATION_KNOWLEDGE_NOT_APPROVED", "知识库引用与已发布基线不一致", 403,
                )
        if llm_nodes:
            approved_nodes = {node.id: node for node in approved.graph.nodes if node.kind == NodeKind.LLM}
            if (
                any(approved_nodes.get(node.id) != node for node in llm_nodes)
                or bundle.model_bindings != approved.model_bindings
                or bundle.skill_bindings != approved.skill_bindings
            ):
                raise InputRejectedError(
                    "SIMULATION_LLM_NOT_APPROVED", "模型节点及其工具/Skill依赖与人工发布基线不一致", 403,
                    correction="本次未启动模拟；保留已发布模型节点及精确依赖，新增或改动调用配置需要人工验证。",
                )
        workflow_codes = {
            NodeKind.TOOL: "SIMULATION_TOOL_NOT_APPROVED",
            NodeKind.AGENT: "SIMULATION_AGENT_NOT_APPROVED",
            NodeKind.POLICY: "SIMULATION_POLICY_NOT_APPROVED",
        }
        for kind, nodes in workflow_nodes.items():
            if not nodes:
                continue
            approved_nodes = {
                node.id: node for node in approved.graph.nodes if node.kind == kind
            }
            if any(approved_nodes.get(node.id) != node for node in nodes):
                raise InputRejectedError(
                    workflow_codes[kind],
                    f"{kind.value.upper()} 节点与人工发布基线不一致",
                    403,
                    correction="本次未启动模拟；保留已发布 Workflow 节点及精确引用，新增或改动配置需要人工验证。",
                )
        for name, operation in bundle.operations.items():
            connection = bundle.connections[operation.connection_ref]
            if (
                approved.operations.get(name) != operation
                or approved.connections.get(operation.connection_ref) != connection
            ):
                raise InputRejectedError(
                    "SIMULATION_OPERATION_NOT_APPROVED",
                    "新的取数操作不能经 Agent 模拟执行，请先完成人工治理",
                    403, correction="本次未启动模拟；可继续静态检查并说明人工验证要求。不得发布、批准或自动重试新查询。",
                )
            if connection.kind != "doris":
                continue
            access = await self.authorizer.authorize(
                connection.id, connection.config.database or "", context
            )
            if access.connection != connection:
                raise DomainError("DORIS_ACCESS_DENIED", "模拟连接与授权的固定版本不一致", 403)
            # SQLPolicy 的安全星号展开只用于其返回 SQL；Runner 执行原操作，故这里禁止星号。
            if validate_read_query(operation.query or "").find(exp.Star) is not None:
                raise DomainError(
                    "DORIS_QUERY_REJECTED", "Agent 模拟的 Doris 操作必须显式列出授权字段"
                )
            self.sql_policy.validate(operation.query or "", access.binding.database, access.columns)
            if (
                operation.max_rows > access.binding.max_rows
                or operation.timeout_seconds * 1000 > access.binding.timeout_ms
                or operation.max_bytes > DorisLimits.MAX_BYTES
            ):
                raise DomainError(
                    "DORIS_RESOURCE_EXHAUSTED", "已发布取数操作超出此 Agent 的 Doris 配额", 403
                )
