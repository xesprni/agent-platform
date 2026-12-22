"""严格成员校验与联合精确键；不依赖数据库字符排序规则。"""

import hashlib
import json
import math
from datetime import UTC, datetime
from decimal import Decimal

from pydantic import JsonValue

from agent_platform.modules.lists.contracts import (
    ListDefinition,
    ListErrorCode,
    ListFieldDefinition,
    ListFieldType,
    ListKind,
    ListLimits,
)
from agent_platform.shared.contracts import InputRejectedError


def _canonical(value: JsonValue) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def definition_digest(kind: ListKind, definition: ListDefinition) -> str:
    """摘要固定字段含义与顺序；显示名称变化不改变字段契约。"""
    body: dict[str, JsonValue] = {
        "kind": kind.value,
        "fields": [
            {"name": item.name, "type": item.type.value, "required": item.required}
            for item in definition.fields
        ],
        "match_fields": list(definition.match_fields),
    }
    return hashlib.sha256(_canonical(body).encode()).hexdigest()


class ListKeyCodec:
    """值类型严格；datetime 统一 UTC，数值不和布尔或字符串混同。"""

    @staticmethod
    def normalize(field: ListFieldDefinition, value: JsonValue) -> JsonValue:
        """返回可存储值；错误只给字段位置，不泄露输入原文。"""
        valid = False
        if field.type == ListFieldType.STRING:
            valid = isinstance(value, str) and len(value) <= ListLimits.MAX_TEXT_LENGTH
        elif field.type == ListFieldType.INTEGER:
            valid = type(value) is int and abs(value) <= ListLimits.MAX_SAFE_INTEGER
        elif field.type == ListFieldType.NUMBER:
            if type(value) is int:
                valid = abs(value) <= ListLimits.MAX_SAFE_INTEGER
            elif isinstance(value, float):
                valid = math.isfinite(value)
        elif field.type == ListFieldType.BOOLEAN:
            valid = type(value) is bool
        elif field.type == ListFieldType.DATETIME and isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
                valid = parsed.tzinfo is not None
                if valid:
                    return parsed.astimezone(UTC).isoformat(timespec="microseconds")
            except ValueError:
                valid = False
        if not valid:
            raise InputRejectedError(
                ListErrorCode.FIELD_INVALID, f"字段 values.{field.name} 类型或范围错误", 422
            )
        return value

    @classmethod
    def validate(
        cls, definition: ListDefinition, values: dict[str, JsonValue], *, match_only: bool = False
    ) -> dict[str, JsonValue]:
        """成员接受定义内字段；匹配查询必须且只能提供全部键字段。"""
        fields = {field.name: field for field in definition.fields}
        allowed = set(definition.match_fields) if match_only else set(fields)
        unknown = set(values) - allowed
        if unknown:
            raise InputRejectedError(ListErrorCode.FIELD_INVALID, f"未知字段 values.{min(unknown)}", 422)
        required = (
            set(definition.match_fields)
            if match_only
            else {field.name for field in definition.fields if field.required}
        )
        missing = required - set(values)
        if missing:
            raise InputRejectedError(
                ListErrorCode.KEY_INCOMPLETE if match_only else ListErrorCode.FIELD_INVALID,
                f"缺少必填字段 values.{min(missing)}",
                422,
            )
        normalized = {name: cls.normalize(fields[name], value) for name, value in values.items()}
        if len(_canonical(normalized).encode()) > ListLimits.MAX_MEMBER_BYTES:
            raise InputRejectedError(ListErrorCode.ENTRY_TOO_LARGE, "成员字段正文超过容量预算", 422)
        return normalized

    @classmethod
    def digest(cls, definition: ListDefinition, values: dict[str, JsonValue]) -> str:
        """仅包含匹配字段契约，新增可选信息字段不改变已有成员索引。"""
        fields = {field.name: field for field in definition.fields}
        query = {name: values[name] for name in definition.match_fields if name in values}
        normalized = cls.validate(definition, query, match_only=True)
        parts: list[JsonValue] = []
        for name in definition.match_fields:
            field, value = fields[name], normalized[name]
            if field.type == ListFieldType.NUMBER:
                numeric = Decimal(str(value))
                value = "0" if numeric.is_zero() else str(numeric.normalize())
            parts.append({"name": name, "type": field.type.value, "value": value})
        return hashlib.sha256(_canonical(parts).encode()).hexdigest()
