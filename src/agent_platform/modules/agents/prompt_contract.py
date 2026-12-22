"""提示词协议校验：旧封装保持原义，新协议校验用户值，Schema 永不访问网络。"""
from dataclasses import dataclass
from string import Formatter
from typing import Final

import jsonschema
from referencing import Registry
from referencing.exceptions import Unresolvable

from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, check_size


class PromptLimits:
    """限制校验规模，防止大示例或深 Schema 耗尽请求线程。"""

    SCHEMA_BYTES: Final = 64000
    SCHEMA_DEPTH: Final = 24
    SCHEMA_NODES: Final = 4000
    INPUT_BYTES: Final = 1048576
    MESSAGE_BYTES: Final = 65535


@dataclass(frozen=True, kw_only=True)
class PromptInput:
    """仅承载用户数据；身份/策略范围由独立上下文提供。"""

    content: str
    structured_input: JsonObject | None = None


class PromptContractService:
    """配置、预览、发送、计划和输出共用相同的有限校验器。"""

    @staticmethod
    def schema(schema: JsonObject) -> None:
        """只允许本地引用；即使旧配置也不允许从验证器发起网络请求。"""
        check_size(schema, PromptLimits.SCHEMA_BYTES)
        pending: list[tuple[object, int]] = [(schema, 0)]
        nodes = 0
        while pending:
            value, depth = pending.pop()
            nodes += 1
            if depth > PromptLimits.SCHEMA_DEPTH or nodes > PromptLimits.SCHEMA_NODES:
                raise DomainError("INVALID_AGENT_SCHEMA", "Schema 深度或规模超过限制")
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"$ref", "$dynamicRef"} and (not isinstance(item, str) or not item.startswith("#")):
                        raise DomainError("INVALID_AGENT_SCHEMA", "Schema 仅允许本地 # 引用")
                    if key == "$id":
                        raise DomainError("INVALID_AGENT_SCHEMA", "Schema 不允许改变引用基址的 $id")
                    pending.append((item, depth + 1))
            elif isinstance(value, list):
                pending.extend((item, depth + 1) for item in value)
        try:
            jsonschema.Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as error:
            raise DomainError("INVALID_AGENT_SCHEMA", "JSON Schema 无效") from error

    @classmethod
    def validate_value(cls, schema: JsonObject, value: object, code: str) -> None:
        """无远程 resolver；错误只含受控说明，不泄漏输入正文。"""
        cls.schema(schema)
        try:
            jsonschema.Draft202012Validator(schema, registry=Registry()).validate(value)
        except RecursionError as error:
            raise DomainError("INVALID_AGENT_SCHEMA", "Schema 引用递归超过安全校验深度") from error
        except (jsonschema.ValidationError, Unresolvable) as error:
            raise DomainError(code, "内容不符合配置的 JSON Schema") from error

    @classmethod
    def configuration(cls, config: AgentConfig) -> None:
        prompt = config.prompt
        cls.schema(prompt.input_schema)
        if prompt.output_schema is not None:
            cls.schema(prompt.output_schema)
        if len(set(prompt.allowed_variables)) != len(prompt.allowed_variables):
            raise DomainError("AGENT_TEMPLATE_INVALID", "允许变量不能重复")
        try:
            fields = list(Formatter().parse(prompt.task_template))
        except ValueError as error:
            raise DomainError("AGENT_TEMPLATE_INVALID", "模板括号不匹配") from error
        for _, name, spec, conversion in fields:
            if name is not None and (name not in prompt.allowed_variables or spec or conversion):
                raise DomainError("AGENT_TEMPLATE_INVALID", "模板仅允许已声明的单层变量，不支持格式/转换/属性访问")
        if prompt.output_mode == "text" and prompt.output_schema is not None:
            raise DomainError("AGENT_OUTPUT_CONFIG_INVALID", "文本输出必须清空输出 Schema")
        if prompt.output_mode == "json_schema" and not prompt.output_schema:
            raise DomainError("AGENT_OUTPUT_CONFIG_INVALID", "结构化输出需要非空 Schema")
        check_size([item.model_dump(mode="json") for item in prompt.examples], PromptLimits.INPUT_BYTES)
        for item in prompt.examples:
            if isinstance(item.input, str) != (prompt.input_mode == "text"):
                raise DomainError("AGENT_EXAMPLE_INVALID", "示例输入类型与输入模式不一致")
            if isinstance(item.output, str) != (prompt.output_mode == "text"):
                raise DomainError("AGENT_EXAMPLE_INVALID", "示例输出类型与输出模式不一致")
            cls.validate_value(prompt.input_schema, item.input, "AGENT_EXAMPLE_INVALID")
            if prompt.output_schema is not None:
                cls.validate_value(prompt.output_schema, item.output, "AGENT_EXAMPLE_INVALID")

    @classmethod
    def input(cls, config: AgentConfig, value: PromptInput) -> None:
        """验证原始用户值，可信上下文不作为用户输入校验或模板指令。"""
        check_size({"content": value.content, "structured_input": value.structured_input}, PromptLimits.INPUT_BYTES)
        # AgentMessage.content 为 MySQL TEXT；字符数上限不能替代 UTF-8 字节预算。
        cls.projection(value)
        prompt = config.prompt
        if prompt.input_mode == "text":
            if not value.content or value.structured_input is not None:
                raise DomainError("AGENT_INPUT_INVALID", "文本模式需要消息正文，不能附带结构化输入")
            target: object = value.content
        else:
            if value.structured_input is None:
                raise DomainError("AGENT_INPUT_INVALID", "JSON 模式需要结构化对象")
            target = value.structured_input
        cls.validate_value(prompt.input_schema, target, "AGENT_INPUT_INVALID")

    @staticmethod
    def projection(value: PromptInput) -> str:
        """生成消息投影；超过 MySQL TEXT 的 UTF-8 上限时以 413 拒绝。

        对象及附加说明一起计量，不截断用户输入；预览和持久化复用本边界。
        """
        if value.structured_input is None:
            content = value.content
        else:
            content = canonical_json(value.structured_input) + ("\n附加说明：" + value.content if value.content else "")
        if len(content.encode("utf-8")) > PromptLimits.MESSAGE_BYTES:
            raise DomainError("PAYLOAD_TOO_LARGE", "消息文本与 JSON 投影超过65535字节，请缩小输入", 413)
        return content
