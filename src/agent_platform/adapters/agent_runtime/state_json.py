"""SQL Server 持久化的 JSON 边界。元数据不执行任意对象的 repr，比较保留类型和缺失语义。"""

import json
from datetime import datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from pydantic import BaseModel


def _normalize(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("元数据不能包含非有限数字")
        return str(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python")
    raise TypeError("检查点元数据含不支持的类型")


def metadata_json(value: object) -> str:
    """稳定编码扩展类型，拒绝 NaN、Infinity 及不支持的对象。"""
    return json.dumps(
        value,
        default=_normalize,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def equal(left: object, right: object) -> bool:
    """对象成员顺序无关，布尔、整数和浮点数互不隐式转换。"""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def compare(actual: object, predicate: object) -> bool:
    """Store 支持精确字典和比较操作。异类型值不参加排序，字符串按 Unicode 顺序。"""
    if not isinstance(predicate, dict) or not any(str(key).startswith("$") for key in predicate):
        return equal(actual, predicate)
    for operation, expected in predicate.items():
        if operation in ("$eq", "$ne"):
            if equal(actual, expected) != (operation == "$eq"):
                return False
            continue
        if operation not in ("$gt", "$gte", "$lt", "$lte"):
            raise ValueError("不支持的 Store 过滤操作")
        if (
            type(actual) is not type(expected)
            or isinstance(actual, bool)
            or not isinstance(actual, (int, float, str))
        ):
            return False
        if isinstance(actual, str) and isinstance(expected, str):
            order = (actual > expected) - (actual < expected)
        elif isinstance(actual, (float, int)) and isinstance(expected, (float, int)):
            order = (actual > expected) - (actual < expected)
        else:
            return False
        if not {"$gt": order > 0, "$gte": order >= 0, "$lt": order < 0, "$lte": order <= 0}[
            operation
        ]:
            return False
    return True
