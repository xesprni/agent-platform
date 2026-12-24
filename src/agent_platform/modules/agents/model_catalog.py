"""模型能力的非秘密投影和校验，历史修订能力不被当前配置覆盖。"""
from dataclasses import dataclass

from pydantic import TypeAdapter

from agent_platform.modules.agent_cli.contracts import CliLimits
from agent_platform.modules.agents.schemas import AgentConfig, ModelCapabilities
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import STRING_LIST_ADAPTER


@dataclass(frozen=True, kw_only=True)
class ModelRequirements:
    """实际请求使用的模型能力；Agent 与策略节点共用。"""

    model_id: str
    streaming: bool = False
    structured_output: bool = False
    temperature: bool = False
    top_p: bool = False


class ModelCatalog:
    """能力由管理员登记，目录查询不代表供应商能力实测。"""

    @staticmethod
    def validate(config: JsonObject) -> None:
        overrides = TypeAdapter(dict[str, ModelCapabilities]).validate_python(config.get("model_capabilities", {}))
        if not set(overrides).issubset(STRING_LIST_ADAPTER.validate_python(config["model_ids"])):
            raise DomainError("MODEL_CAPABILITY_INVALID", "能力覆盖项必须属于登记的模型 ID")

    @staticmethod
    def capabilities(config: JsonObject, model_id: str) -> ModelCapabilities:
        overrides = TypeAdapter(dict[str, ModelCapabilities]).validate_python(config.get("model_capabilities", {}))
        return overrides.get(model_id) or ModelCapabilities.model_validate(config["capabilities"])

    @classmethod
    def require(cls, config: JsonObject, agent: AgentConfig) -> None:
        """固定版本和当前版本分别校验，不通过取最新配置放宽旧请求。"""
        if config.get("provider") == CliLimits.PROVIDER:
            if (agent.skills or agent.tools.knowledge_base_ids or agent.tools.builtin or agent.tools.mcp_connections
                or agent.tools.database_connections or agent.tools.doris_connections
                or agent.model.retry.max_retries or agent.workspace.mode != "read_only"):
                raise DomainError("CLI_TEXT_ONLY", "CLI 仅支持纯文本，请关闭重试、工具与技能并选择只读工作区", 422)
        cls.require_capabilities(config, ModelRequirements(model_id=agent.model.model_id,
            streaming=agent.model.streaming, structured_output=agent.prompt.output_schema is not None,
            temperature=agent.model.temperature is not None, top_p=agent.model.top_p is not None))

    @classmethod
    def require_capabilities(cls, config: JsonObject, requested: ModelRequirements) -> None:
        """按固定或当前声明校验同一窄契约，不提升未声明能力。"""
        capabilities = cls.capabilities(config, requested.model_id)
        for name in ("streaming", "structured_output", "temperature", "top_p"):
            if getattr(requested, name) and not getattr(capabilities, name):
                raise DomainError("MODEL_CAPABILITY_UNSUPPORTED", f"模型未声明 {name} 能力")
