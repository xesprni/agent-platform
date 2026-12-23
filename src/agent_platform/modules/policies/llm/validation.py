"""LLM 编译预检与纯模板渲染；不访问资产数据库或模型供应商。"""

import re
from string import Formatter
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from agent_platform.modules.agents.model_catalog import ModelCatalog, ModelRequirements
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.policies.llm.contracts import (
    LlmLimits,
    LlmOutputMode,
    PolicyAssetBinding,
    PolicyLlmConfig,
    PolicyLlmDependencies,
)
from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle, PolicyNode
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import canonical_json, check_size, digest
from agent_platform.shared.schemas import STRING_LIST_ADAPTER, JsonObject

_PolicyAssetBindings = Annotated[dict[str, PolicyAssetBinding], Field(max_length=LlmLimits.MAX_BINDINGS)]
_ASSET_BINDINGS_ADAPTER = TypeAdapter(_PolicyAssetBindings)


def text_output_schema() -> JsonObject:
    """文本唯一出口；返回独立对象，不能修改全局共享 Schema。"""
    return {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"], "additionalProperties": False}


def llm_output_schema(node: PolicyNode) -> JsonObject:
    """模式决定最终数据类型，编译和执行共用。"""
    return text_output_schema() if node.config.llm and node.config.llm.output_mode == LlmOutputMode.TEXT else node.config.output_schema


def model_requirements(config: PolicyLlmConfig) -> ModelRequirements:
    """投影请求实际使用的能力，不制造 Agent 配置。"""
    return ModelRequirements(model_id=config.model_id, structured_output=config.output_mode == LlmOutputMode.JSON_SCHEMA,
        temperature=config.temperature is not None, top_p=config.top_p is not None)


def skill_snapshots(config: PolicyLlmConfig, bundle: PolicyBundle) -> list[JsonObject]:
    """按用户选择顺序构造固定包视图，不加载 latest 或任意路径。"""
    return [{"id": bundle.skill_bindings[name].asset_id, **bundle.skill_bindings[name].config} for name in config.skills]


def render_template(template: str, bound: JsonObject) -> str:
    """只替换局部变量，嵌入值不再求值；格式化器仅用于识别转义花括号。"""
    try:
        segments = list(Formatter().parse(template))
    except ValueError as error:
        raise InputRejectedError("LLM_TEMPLATE_INVALID", "提示词花括号不完整") from error
    parts: list[str] = []
    for literal, name, specification, conversion in segments:
        parts.append(literal)
        if name is None:
            continue
        if specification or conversion or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise InputRejectedError("LLM_TEMPLATE_INVALID", "提示词只允许局部变量，不支持属性访问或格式化表达式")
        if name == "input":
            parts.append(canonical_json(bound))
        elif name in bound:
            value = bound[name]
            parts.append(value if isinstance(value, str) else canonical_json(value))
        else:
            raise InputRejectedError("LLM_TEMPLATE_VARIABLE_MISSING", f"提示词变量未绑定：{name}")
    result = "".join(parts)
    check_size(result, LlmLimits.MAX_BYTES)
    return result


def validate_asset_digest(binding: PolicyAssetBinding) -> None:
    """公开快照摘要先静态校验，真实资产归属由应用层复验。"""
    if digest(binding.config) != binding.digest:
        raise DomainError("LLM_ASSET_SNAPSHOT_MISMATCH", "模型或 Skill 固定正文与摘要不一致")


def validate_llm_bundle(bundle: PolicyBundle) -> None:
    """完整固定引用及有界配置预检；不对未选工具进行隐式授权。"""
    from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility

    for binding in [*bundle.model_bindings.values(), *bundle.skill_bindings.values()]:
        validate_asset_digest(binding)
    for node in bundle.graph.nodes:
        config = node.config.llm
        if node.kind != NodeKind.LLM:
            if config is not None:
                raise InputRejectedError("LLM_OWNER_INVALID", "只有 LLM 节点可配置模型调用")
            continue
        if config is None or config.model_ref not in bundle.model_bindings or not config.model_id.strip():
            raise InputRejectedError("LLM_MODEL_MISSING", "LLM 节点必须选择固定模型连接和模型")
        if any(name not in bundle.skill_bindings for name in config.skills):
            raise InputRejectedError("LLM_SKILL_MISSING", "LLM 节点引用不存在的 Skill 修订")
        for name in config.tools.builtin:
            PolicyToolEligibility.require(name)
        if (config.tools.builtin or config.skills) and not config.max_tool_calls:
            raise InputRejectedError("LLM_TOOL_BUDGET_INVALID", "使用工具或 Skill 必须提供工具调用预算")
        render_template(config.task_template, {name: "" for name in node.bindings})
        binding = bundle.model_bindings[config.model_ref]
        try:
            model_ids = STRING_LIST_ADAPTER.validate_python(binding.config.get("model_ids"))
            if config.model_id not in model_ids:
                raise InputRejectedError("LLM_MODEL_UNREGISTERED", "所选模型不在固定连接目录中")
            ModelCatalog.require_capabilities(binding.config, model_requirements(config))
            SkillPresentationPlan.create(skill_snapshots(config, bundle))
        except ValidationError as error:
            raise InputRejectedError("LLM_ASSET_CONFIG_INVALID", "固定模型或 Skill 配置无效") from error
        if config.output_mode == LlmOutputMode.TEXT:
            if node.config.output_schema and node.config.output_schema != text_output_schema():
                raise InputRejectedError("LLM_OUTPUT_SCHEMA_CONFLICT", "文本模式仅输出 text 字段")
        elif node.config.output_schema.get("type") != "object":
            raise InputRejectedError("LLM_OUTPUT_SCHEMA_REQUIRED", "JSON 模式必须声明对象输出 Schema")
        if node.config.quality.max_age_seconds is not None or node.config.quality.require_watermark or node.config.quality.watermark_path:
            raise InputRejectedError("LLM_QUALITY_CONFLICT", "模型结果不声明外部数据水位或最大年龄")


def draft_llm_selection(bundle: JsonObject) -> PolicyLlmDependencies:
    """未完成主图仍可保存，但显式 LLM 配置、固定依赖及审批禁令不容错吞掉。"""
    from agent_platform.modules.policies.llm.eligibility import PolicyToolEligibility
    from agent_platform.shared.input_validation import InputValidation

    graph = bundle.get("graph")
    nodes = graph.get("nodes", []) if isinstance(graph, dict) else []
    selected: list[PolicyLlmConfig] = []
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            config = node.get("config")
            llm = config.get("llm") if isinstance(config, dict) else None
            if llm is None:
                continue
            if node.get("kind") != NodeKind.LLM:
                raise InputRejectedError("LLM_OWNER_INVALID", "只有 LLM 节点可配置模型调用")
            try:
                parsed = PolicyLlmConfig.model_validate(llm)
            except ValidationError as error:
                raise InputValidation.rejected(error, message="LLM 节点配置无效") from None
            for name in parsed.tools.builtin:
                PolicyToolEligibility.require(name)
            selected.append(parsed)
    try:
        return PolicyLlmDependencies(
            model_bindings=_ASSET_BINDINGS_ADAPTER.validate_python(bundle.get("model_bindings", {})),
            skill_bindings=_ASSET_BINDINGS_ADAPTER.validate_python(bundle.get("skill_bindings", {})),
            configs=tuple(selected),
        )
    except ValidationError as error:
        raise InputValidation.rejected(error, message="模型或 Skill 固定依赖无效") from None
