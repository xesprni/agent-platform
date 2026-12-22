"""Agent策略维护范围；历史数据仍单独使用固定policy_ids，不继承tenant维护。"""

from sqlalchemy import true
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError


class AgentPolicyAccess:
    """仅表达固定Profile范围，调用方仍必须验证实时身份、可信租户和会话。"""

    @staticmethod
    def permits(config: AgentConfig | ToolConfiguration, policy_id: str) -> bool:
        """tenant授权只作用于当前可信租户，不能代替ORM租户过滤。"""
        return config.permissions.policy_scope == "tenant" or policy_id in config.permissions.policy_ids

    @classmethod
    def require(cls, config: AgentConfig | ToolConfiguration, policy_id: str) -> None:
        """越维护范围拒绝；空selected范围不授予任何对象。"""
        if not cls.permits(config, policy_id):
            raise DomainError("POLICY_SCOPE_FORBIDDEN", "策略不在当前 Profile 的维护范围", 403)

    @staticmethod
    def condition(config: AgentConfig | ToolConfiguration) -> ColumnElement[bool]:
        """提供分页前ORM范围条件；租户与软删由业务Reader共同限定。"""
        return true() if config.permissions.policy_scope == "tenant" else Policy.uid.in_([parse_public_uid(value) for value in config.permissions.policy_ids])
