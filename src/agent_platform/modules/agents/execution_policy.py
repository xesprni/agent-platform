"""固定运行模式的工具能力边界；不能靠模型提示或新建配置过滤代替。"""
from typing import Final

from agent_platform.modules.agents.grafana_mcp import GrafanaMCP
from agent_platform.modules.agents.tool_names import PolicyToolNames
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError


class AgentExecutionPolicy:
    """定时分析只允许部署级 Grafana 查询入口，仍禁止发布规则及自定义 MCP。"""

    ANALYSIS_MODE: Final = "ANALYSIS"
    PUBLISH_TOOLS: Final = frozenset({
        "rules.publish", "rules_publish", PolicyToolNames.ROLLBACK, "rules_rollback",
        PolicyToolNames.DELETE, "rules_delete_policy",
    })
    MCP_PREFIX: Final = "mcp_"

    @classmethod
    def allows(cls, claim: RunClaim, name: str, *, external: bool = False) -> bool:
        """仅豁免两个固定名称，显式连接一律用 external=True，不能通过同名工具绕过。"""
        return claim.mode != cls.ANALYSIS_MODE or not (
            external
            or name in cls.PUBLISH_TOOLS
            or (name.startswith(cls.MCP_PREFIX) and name not in GrafanaMCP.DESCRIPTIONS)
        )

    @classmethod
    def require(cls, claim: RunClaim, name: str, *, external: bool = False) -> None:
        """在真实调用前复核；不允许旧 pending 任务绕过目录过滤。"""
        if not cls.allows(claim, name, external=external):
            raise DomainError(
                "AGENT_ANALYSIS_TOOL_DENIED",
                "定时分析不能发布、回退、删除策略或调用自定义 MCP",
                403,
            )
