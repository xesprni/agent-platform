"""纯函数冻结 Redis 键和值映射；补投只读取固定命令，不再解释活跃策略。"""

import math
import re

from pydantic import JsonValue

from agent_platform.modules.policies.compiler import read_path
from agent_platform.modules.policies.output_contracts import (
    OutputLimits,
    OutputValue,
    RedisDataType,
    RedisOutput,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


def resolve_value(binding: OutputValue, context: JsonObject) -> JsonValue:
    """缺少路径明确失败；null 是可编码值，不按假值兜底。"""
    try:
        return read_path(context, binding.path) if binding.path is not None else binding.literal
    except DomainError:
        raise DomainError("OUTPUT_FIELD_MISSING", "结果映射引用的字段不存在") from None


def encode_value(value: JsonValue) -> str:
    """字符串原样写入，其他合法 JSON 使用规范化编码；禁止非有限浮点。"""
    return value if isinstance(value, str) else canonical_json(value)


def render_template(template: str, context: JsonObject) -> str:
    """模板只接受非空标量，避免把对象或null误拼成目的键。"""

    def substitute(match: re.Match[str]) -> str:
        value = resolve_value(OutputValue(path=match.group(1)), context)
        if value is None or isinstance(value, (list, dict)) or value == "":
            raise DomainError("OUTPUT_KEY_TYPE", "目的键/字段占位符必须是非空标量")
        return encode_value(value)

    rendered = OutputLimits.PLACEHOLDER.sub(substitute, template)
    if not rendered or len(rendered.encode()) > OutputLimits.MAX_KEY_BYTES or "\x00" in rendered:
        raise DomainError("OUTPUT_KEY_INVALID", "目的键/字段为空、包含空字符或超过大小限制")
    if rendered.startswith("__ap_delivery:"):
        raise DomainError("OUTPUT_KEY_RESERVED", "目的键不能使用投递回执保留前缀")
    return rendered


def freeze_redis(config: RedisOutput, context: JsonObject) -> JsonObject:
    """每事件最多写一个元素或有界字段集合，保持跨类型的幂等恢复边界。"""
    command: JsonObject = {
        "data_type": config.data_type.value,
        "key": render_template(config.key_template, context),
    }
    if config.data_type in {RedisDataType.HASH, RedisDataType.STREAM}:
        fields: dict[str, JsonValue] = {}
        for name, binding in config.fields.items():
            rendered = render_template(name, context)
            if rendered in fields:
                raise DomainError("OUTPUT_FIELD_COLLISION", "映射后的 Redis 字段名重复")
            fields[rendered] = encode_value(resolve_value(binding, context))
        command["fields"] = fields
    else:
        command["value"] = encode_value(resolve_value(config.value, context))
    if config.score is not None:
        score = resolve_value(config.score, context)
        try:
            finite = (
                isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(float(score))
            )
        except (OverflowError, ValueError):
            finite = False
        if not finite:
            raise DomainError("OUTPUT_SCORE_TYPE", "ZSet 分数必须是有限数值")
        command["score"] = score
    return command
