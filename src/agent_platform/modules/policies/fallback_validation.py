"""未完成草稿的独立兜底校验，不要求整个图已经可编译。"""

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from agent_platform.modules.policies.compiler import validate_schema, validate_value
from agent_platform.modules.policies.schemas import JsonObject, PolicyFallback
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


def validate_fallback_output(fallback: PolicyFallback, schema: JsonObject) -> None:
    """先校验固定值和字段形状。依赖真实编号的取值约束与组合约束在终态校验。"""
    validate_schema(schema)
    field = fallback.business_id_field
    if field is None:
        validate_value(fallback.result, schema)
        return
    # 空串仅用于静态类型与字段位置检查，永不保存或发送为业务编号。
    shape = {**fallback.result, field: ""}
    for error in Draft202012Validator(schema).iter_errors(shape):
        path = list(error.absolute_path)
        if path == [field] and error.validator != "type":
            continue
        if not path and error.validator in {"oneOf", "anyOf", "not", "enum", "const"}:
            continue
        raise InputRejectedError(
            "TYPE_MISMATCH", f"兜底不符合输出约束：{'.'.join(map(str, path)) or '$'}"
        )


def validate_fallback_configuration(raw: JsonObject) -> None:
    """保存前验证显式兜底及输出契约；错误不允许被未完成图的兼容路径吞掉。"""
    if raw.get("fallback") is None:
        return
    try:
        fallback = PolicyFallback.model_validate(raw["fallback"])
        schema = JSON_OBJECT_ADAPTER.validate_python(raw.get("output_schema", {}))
        validate_fallback_output(fallback, schema)
    except (ValidationError, ValueError, TypeError, DomainError) as error:
        raise InputRejectedError(
            "INVALID_FALLBACK", "兜底结果必须是符合输出契约的有限 JSON 对象"
        ) from error
