"""只加载最新可执行配置；历史投影保留原JSON，不恢复旧执行解释。"""
from copy import deepcopy
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import ValidationError

from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


@dataclass(frozen=True, kw_only=True)
class LoadedAgentConfig:
    """原始事实与运行对象分开，摘要始终基于原始保存正文。"""
    raw: JsonObject
    config: AgentConfig


class AgentConfigLoader:
    """新执行只接受明确v4/prompt2；不补版本、不做迁移、不同图不续旧checkpoint。"""

    SCHEMA_VERSION: Final = 4
    PROMPT_PROTOCOL_VERSION: Final = 2

    @staticmethod
    def is_latest(value: object) -> bool:
        """只判协议标记，用于只读提示；不意味着配置或权限已经验证。"""
        return (isinstance(value, dict) and value.get("schema_version") == AgentConfigLoader.SCHEMA_VERSION
                and isinstance(value.get("prompt"), dict)
                and value["prompt"].get("protocol_version") == AgentConfigLoader.PROMPT_PROTOCOL_VERSION)

    @classmethod
    def load(cls, value: object, schema_version: int | None = None) -> LoadedAgentConfig:
        """旧/缺失版本明确拒绝，数据库标记不一致也不能自动纠正。"""
        try:
            raw = JSON_OBJECT_ADAPTER.validate_python(deepcopy(value))
        except ValidationError as error:
            raise DomainError("AGENT_CONFIG_INVALID", "固定配置不是有效对象，请查看原始修订", 409) from error
        if raw.get("schema_version") != cls.SCHEMA_VERSION:
            raise DomainError("AGENT_SCHEMA_UNSUPPORTED", "此开发配置格式已停用，请新建Agent配置", 409)
        if schema_version is not None and schema_version != cls.SCHEMA_VERSION:
            raise DomainError("AGENT_SCHEMA_MISMATCH", "Agent配置与持久版本标记不一致", 409)
        if not cls.is_latest(raw):
            raise DomainError("AGENT_PROMPT_UNSUPPORTED", "此提示词配置格式已停用，请新建Agent配置", 409)
        try:
            config = AgentConfig.model_validate(raw)
        except ValidationError as error:
            raise DomainError("AGENT_CONFIG_INVALID", "固定配置不完整或已不受支持，请查看原始修订", 409) from error
        return LoadedAgentConfig(raw=raw, config=config)

    @staticmethod
    def for_new_revision(config: AgentConfig) -> AgentConfig:
        """仅复制类型化最新配置；不升级旧正文，不修改已存历史。"""
        return AgentConfigLoader.load(config.model_dump(mode="json")).config

    @classmethod
    def for_display(cls, value: object) -> AgentConfig | None:
        """目录可展示旧记录的标识/状态，绝不为显示而构造旧执行对象。"""
        if not cls.is_latest(value):
            return None
        try:
            return cls.load(value).config
        except (DomainError, ValidationError):
            return None

    @staticmethod
    def policy_ids(value: object) -> list[str]:
        """只投影已存资源引用，无默认授权，不运行历史协议解释。"""
        if not isinstance(value, dict) or not isinstance(value.get("permissions"), dict):
            return []
        identifiers = value["permissions"].get("policy_ids")
        return identifiers if isinstance(identifiers, list) and len(identifiers) <= 100 and all(isinstance(item, str) for item in identifiers) else []

    @staticmethod
    def policy_scope(value: object) -> Literal["selected", "tenant"]:
        """生效目录仅明确tenant才扩大维护；不改写历史配置正文。"""
        if isinstance(value, dict) and isinstance(value.get("permissions"), dict):
            if value["permissions"].get("policy_scope") == "tenant":
                return "tenant"
        return "selected"
