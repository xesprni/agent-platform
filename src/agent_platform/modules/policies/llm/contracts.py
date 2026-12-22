"""LLM 节点的固定配置及目录协议；身份和凭据不属于可编辑配置。"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pydantic import Field, model_validator

from agent_platform.modules.agents.tool_contracts import ResourcePermissions, ToolBindings
from agent_platform.shared.schemas import JsonObject, StrictModel


class LlmLimits:
    """有界节点循环及公开配置默认；部署并发限制另由 Settings 管理。"""

    REQUEST_SECONDS: Final = 30
    NODE_SECONDS: Final = 60
    OUTPUT_TOKENS: Final = 4096
    MODEL_CALLS: Final = 8
    TOOL_CALLS: Final = 16
    TOTAL_TOKENS: Final = 32768
    MAX_MODEL_CALLS: Final = 64
    MAX_TOOL_CALLS: Final = 128
    MAX_TOKENS: Final = 1048576
    MAX_OUTPUT_TOKENS: Final = 128000
    MAX_SECONDS: Final = 300
    MAX_EVIDENCE_BYTES: Final = 8 * 1024 * 1024
    TRACE_STEP_BYTES: Final = 2048
    MAX_BYTES: Final = 1048576
    MAX_BINDINGS: Final = 64
    MAX_SKILLS: Final = 16
    SYSTEM_CHARACTERS: Final = 32000
    TEMPLATE_CHARACTERS: Final = 16000
    MAX_TOOL_NAME: Final = 128
    MAX_CALL_ID: Final = 128
    MAX_TOOL_ARGUMENTS: Final = 65535
    CATALOG_PAGE: Final = 30
    CATALOG_MAX_PAGE: Final = 100
    CHILD_DEPTH: Final = 4
    EVIDENCE_VERSION: Final = 1


class LlmOutputMode(StrEnum):
    """最终响应模式；中间工具消息不作为最终节点输出。"""

    TEXT = "text"
    JSON_SCHEMA = "json_schema"


class PolicyAssetBinding(StrictModel):
    """资产公开精确修订快照；保存和使用时都核验真实资产，config 不含秘密。"""

    asset_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    config: JsonObject


class PolicyLlmConfig(StrictModel):
    """节点内多轮配置；空模型引用允许编辑中草稿，编译和执行必须拒绝。"""

    model_ref: str = Field(default="", max_length=128)
    model_id: str = Field(default="", max_length=200)
    system_prompt: str = Field(default="", max_length=LlmLimits.SYSTEM_CHARACTERS)
    task_template: str = Field(default="{input}", max_length=LlmLimits.TEMPLATE_CHARACTERS)
    output_mode: LlmOutputMode = LlmOutputMode.TEXT
    skills: list[str] = Field(default_factory=list, max_length=LlmLimits.MAX_SKILLS)
    tools: ToolBindings = Field(default_factory=ToolBindings)
    permissions: ResourcePermissions = Field(default_factory=ResourcePermissions)
    request_timeout_seconds: int = Field(default=LlmLimits.REQUEST_SECONDS, ge=1, le=LlmLimits.MAX_SECONDS)
    timeout_seconds: int = Field(default=LlmLimits.NODE_SECONDS, ge=1, le=LlmLimits.MAX_SECONDS)
    max_output_tokens: int = Field(default=LlmLimits.OUTPUT_TOKENS, ge=1, le=LlmLimits.MAX_OUTPUT_TOKENS)
    max_model_calls: int = Field(default=LlmLimits.MODEL_CALLS, ge=1, le=LlmLimits.MAX_MODEL_CALLS)
    max_tool_calls: int = Field(default=LlmLimits.TOOL_CALLS, ge=0, le=LlmLimits.MAX_TOOL_CALLS)
    max_tokens: int = Field(default=LlmLimits.TOTAL_TOKENS, ge=1, le=LlmLimits.MAX_TOKENS)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)

    @model_validator(mode="after")
    def unique_bindings(self) -> "PolicyLlmConfig":
        """重复选择不增权，不允许用重复名称混淆执行或预算。"""
        for names in (self.skills, self.tools.builtin):
            if len(names) != len(set(names)) or any(not value.strip() for value in names):
                raise ValueError("工具和 Skill 不能重复或为空")
        if self.max_output_tokens > self.max_tokens:
            raise ValueError("单次输出 token 不能超过节点总 token 预算")
        return self


class PolicyToolOption(StrictModel):
    """目录只描述资格与输入，不替代每次执行授权。"""

    name: str
    description: str
    permissions: list[str]
    side_effect: bool
    available: bool
    unavailable_reason: str | None
    input_schema: JsonObject


class PolicyToolCatalog(StrictModel):
    """有界工具目录；禁止一次加载无限扩展的工具 Schema。"""

    items: list[PolicyToolOption]
    default_mcp: str | None = None
    total: int
    offset: int
    limit: int


@dataclass(frozen=True, kw_only=True)
class PolicyLlmDependencies:
    """草稿资产验证投影，不要求尚在编辑的图已经具备可执行结构。"""

    model_bindings: dict[str, PolicyAssetBinding]
    skill_bindings: dict[str, PolicyAssetBinding]
    configs: tuple[PolicyLlmConfig, ...]
