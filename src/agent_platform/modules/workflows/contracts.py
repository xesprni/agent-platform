"""Workflow 执行节点协议；工具权限与 Agent 修订显式固定，输入沿用图绑定。"""

from typing import Final

from pydantic import Field

from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.shared.schemas import StrictModel


class WorkflowLimits:
    """单节点与嵌套调用的资源边界。"""

    TIMEOUT_SECONDS: Final = 120
    MAX_TIMEOUT_SECONDS: Final = 300
    MAX_DEPTH: Final = 4


class WorkflowToolConfig(ToolConfiguration):
    """一次工具调用；参数来自节点 bindings，凭据由既有网关解析。"""

    name: str = Field(default="", max_length=128)
    timeout_seconds: int = Field(
        default=WorkflowLimits.TIMEOUT_SECONDS, ge=1, le=WorkflowLimits.MAX_TIMEOUT_SECONDS
    )


class WorkflowKnowledgeConfig(StrictModel):
    """知识库检索固定资源和修订；查询文本来自节点的 query 输入。"""

    base_id: str = Field(default="", max_length=36)
    revision: int = Field(ge=1)


class WorkflowAgentConfig(StrictModel):
    """调用已发布 Agent 的精确修订，每个父运行/节点使用独立幂等会话。"""

    profile_id: str = Field(default="", max_length=36)
    revision: int = Field(default=1, ge=1)
    task_template: str = Field(default="{input}", max_length=16000)
    timeout_seconds: int = Field(
        default=WorkflowLimits.TIMEOUT_SECONDS, ge=1, le=WorkflowLimits.MAX_TIMEOUT_SECONDS
    )


class WorkflowPolicyConfig(StrictModel):
    """引用已发布策略版本；作为独立子运行执行，不复制规则定义。"""

    policy_id: str = Field(default="", max_length=36)
    version: int = Field(default=1, ge=1)
    timeout_seconds: int = Field(
        default=WorkflowLimits.TIMEOUT_SECONDS, ge=1, le=WorkflowLimits.MAX_TIMEOUT_SECONDS
    )
