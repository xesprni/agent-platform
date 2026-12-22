"""Workflow 编译预检；运行前仍须复验身份、资源修订及工具授权。"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_platform.modules.policies.schemas import PolicyBundle

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility
from agent_platform.modules.policies.llm.validation import render_template
from agent_platform.shared.contracts import InputRejectedError


def validate_workflow_bundle(bundle: "PolicyBundle") -> None:
    """拒绝错放的配置、未选工具、缺失 Agent 和未声明的输出契约。"""
    for node in bundle.graph.nodes:
        if node.config.knowledge is not None and node.kind != "knowledge":
            raise InputRejectedError("WORKFLOW_CONFIG_OWNER", "知识库配置只能放在知识库检索节点")
        if node.kind == "knowledge":
            reference = node.config.knowledge
            if reference is None or not parse_public_uid(reference.base_id):
                raise InputRejectedError("KNOWLEDGE_BASE_REQUIRED", "请选择已登记的知识库及修订")
            if set(node.bindings) != {"query"}:
                raise InputRejectedError("KNOWLEDGE_QUERY_REQUIRED", "知识库节点需绑定 query 问题字段")
        if node.config.tool is not None and node.kind != "tool":
            raise InputRejectedError("WORKFLOW_CONFIG_OWNER", "工具配置只能放在工具节点")
        if node.config.agent is not None and node.kind != "agent":
            raise InputRejectedError("WORKFLOW_CONFIG_OWNER", "Agent 配置只能放在 Agent 节点")
        if node.config.policy is not None and node.kind != "policy":
            raise InputRejectedError("WORKFLOW_CONFIG_OWNER", "策略引用只能放在策略节点")
        if node.kind == "policy" and (
            node.config.policy is None or not node.config.policy.policy_id
        ):
            raise InputRejectedError("WORKFLOW_POLICY_REQUIRED", "策略节点必须选择已发布的策略版本")
        if node.kind == "tool":
            config = node.config.tool
            if config is None or not config.name or config.tools.builtin != [config.name]:
                raise InputRejectedError(
                    "WORKFLOW_TOOL_REQUIRED", "工具节点必须选择一个已登记工具及其授权范围"
                )
            PolicyToolEligibility.require(config.name)
        if node.kind == "agent":
            agent = node.config.agent
            if agent is None or not agent.profile_id:
                raise InputRejectedError(
                    "WORKFLOW_AGENT_REQUIRED", "Agent 节点必须选择已发布的 Agent 修订"
                )
            render_template(agent.task_template, {name: "" for name in node.bindings})
        if (
            node.kind in {"tool", "agent", "policy", "knowledge"}
            and node.config.output_schema.get("type") != "object"
        ):
            raise InputRejectedError("WORKFLOW_OUTPUT_REQUIRED", "执行节点必须声明对象输出 Schema")
