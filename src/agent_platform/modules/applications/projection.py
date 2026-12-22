"""有限JSON Pointer投影；只从固定类型边界重建新对象，绝不透传父对象。"""

import json
from typing import Literal

from jsonpointer import JsonPointer, JsonPointerException
from jsonschema import Draft202012Validator
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    ValidationError,
    model_validator,
)

from agent_platform.modules.applications.constants import ApplicationLimits
from agent_platform.shared.contracts import DomainError


class OutputValue(RootModel[JsonValue]):
    """经过固定schema验证后，再转换为类型明确的JSON值。"""


class OutputLeaf(BaseModel):
    """只保存允许标量类型及有限数组约束；无远程schema或任意扩展关键字。"""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=ApplicationLimits.MAX_PATH_LENGTH)
    types: list[Literal["string", "number", "integer", "boolean", "null", "array"]]
    required: bool
    required_prefixes: list[str] = Field(
        default_factory=list, max_length=ApplicationLimits.MAX_DEPTH
    )
    item_types: list[Literal["string", "number", "integer", "boolean", "null"]] = Field(
        default_factory=list
    )
    max_items: int | None = Field(default=None, ge=0, le=ApplicationLimits.MAX_ARRAY_ITEMS)

    @model_validator(mode="after")
    def finite_leaf(self) -> "OutputLeaf":
        """固定投影损坏也不能获得根对象或无界数组。"""
        parts = JsonPointer(self.path).parts
        if (
            not parts
            or len(parts) > ApplicationLimits.MAX_DEPTH
            or any(not part or "*" in part for part in parts)
            or not self.types
        ):
            raise ValueError("输出路径无效")
        if "array" in self.types and (
            self.max_items is None
            or not self.item_types
            or not set(self.types).issubset({"array", "null"})
        ):
            raise ValueError("数组缺少有限边界")
        return self

    def validation_schema(self) -> dict[str, object]:
        """验证只使用本服务产生的有限schema，不解析请求引用。"""
        value: dict[str, object] = {"type": self.types}
        if "array" in self.types:
            value.update({"items": {"type": self.item_types}, "maxItems": self.max_items})
        return value


class FixedResultProjection(BaseModel):
    """接受快照的独立类型；缺失/损坏时失败关闭。"""

    model_config = ConfigDict(extra="forbid")
    leaves: list[OutputLeaf] = Field(max_length=ApplicationLimits.MAX_PATHS)


class ResultProjector:
    """目录、授权校验、接受快照与安全读取共用同一解释器。"""

    SCALAR_TYPES = frozenset({"string", "number", "integer", "boolean", "null"})

    @staticmethod
    def _types(value: object) -> list[str]:
        """只支持明确type；组合schema和引用不推测公开边界。"""
        if isinstance(value, str):
            return [value]
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return sorted(set(value))
        return []

    def catalog(self, schema: object) -> dict[str, OutputLeaf]:
        """最多扫描有限节点和深度；动态对象、对象数组、组合及引用均不可选。"""
        if (
            not isinstance(schema, dict)
            or len(json.dumps(schema).encode()) > ApplicationLimits.MAX_SCHEMA_BYTES
        ):
            return {}
        result: dict[str, OutputLeaf] = {}
        visited = 0

        def walk(node: object, parts: list[str], required_flags: list[bool]) -> None:
            nonlocal visited
            visited += 1
            if (
                visited > ApplicationLimits.MAX_SCHEMA_FIELDS
                or len(parts) > ApplicationLimits.MAX_DEPTH
            ):
                return
            if not isinstance(node, dict) or any(
                key in node
                for key in (
                    "$ref",
                    "$dynamicRef",
                    "allOf",
                    "oneOf",
                    "anyOf",
                    "not",
                    "if",
                    "then",
                    "else",
                )
            ):
                return
            types = self._types(node.get("type"))
            if types == ["object"]:
                properties = node.get("properties")
                if not isinstance(properties, dict):
                    return
                required_names = node.get("required", [])
                for name, child in list(properties.items())[: ApplicationLimits.MAX_SCHEMA_FIELDS]:
                    if isinstance(name, str) and name and "*" not in name:
                        walk(
                            child,
                            [*parts, name],
                            [
                                *required_flags,
                                isinstance(required_names, list) and name in required_names,
                            ],
                        )
                return
            if not parts or not types:
                return
            path = JsonPointer.from_parts(parts).path
            if len(path) > ApplicationLimits.MAX_PATH_LENGTH:
                return
            value: dict[str, object] = {
                "path": path,
                "types": types,
                "required": all(required_flags),
                "required_prefixes": [
                    JsonPointer.from_parts(parts[: index + 1]).path
                    for index, required in enumerate(required_flags)
                    if required
                ],
            }
            if set(types).issubset(self.SCALAR_TYPES):
                result[str(value["path"])] = OutputLeaf.model_validate(value)
            elif set(types).issubset({"array", "null"}) and "array" in types:
                items = node.get("items")
                maximum = node.get("maxItems")
                if not isinstance(items, dict) or any(
                    key in items for key in ("$ref", "anyOf", "oneOf", "allOf")
                ):
                    return
                item_types = self._types(items.get("type"))
                if (
                    item_types
                    and set(item_types).issubset(self.SCALAR_TYPES)
                    and type(maximum) is int
                    and 0 <= maximum <= ApplicationLimits.MAX_ARRAY_ITEMS
                ):
                    value.update(item_types=item_types, max_items=maximum)
                    result[str(value["path"])] = OutputLeaf.model_validate(value)

        walk(schema, [], [])
        return result

    def freeze(self, schema: object, paths: list[str]) -> FixedResultProjection:
        """授权只可选择目录已有叶子，发布后的不兼容变更在接受前拒绝。"""
        catalog = self.catalog(schema)
        if len(paths) > ApplicationLimits.MAX_PATHS or not set(paths).issubset(catalog):
            raise DomainError("OUTPUT_PROJECTION_CONFLICT", "输出字段与已发布类型契约不兼容", 409)
        return FixedResultProjection(leaves=[catalog[path] for path in sorted(set(paths))])

    def project(
        self, result: object, fixed: object, paths: set[str], max_bytes: int
    ) -> dict[str, JsonValue]:
        """按接受与当前授权的交集逐叶重建；错误不返回原文，不修改运行事实。"""
        try:
            projection = FixedResultProjection.model_validate(fixed)
            output: dict[str, JsonValue] = {}
            for leaf in projection.leaves:
                if leaf.path not in paths:
                    continue
                pointer = JsonPointer(leaf.path)
                value = result
                missing = False
                for index, part in enumerate(pointer.parts):
                    if not isinstance(value, dict):
                        raise ValueError("字段父节点类型不匹配")
                    if part not in value:
                        prefix = JsonPointer.from_parts(pointer.parts[: index + 1]).path
                        if prefix in leaf.required_prefixes or leaf.required:
                            raise ValueError("必填字段缺失")
                        missing = True
                        break
                    value = value[part]
                if missing:
                    continue
                if not Draft202012Validator(leaf.validation_schema()).is_valid(value):
                    raise ValueError("固定输出类型不匹配")
                cursor = output
                for part in pointer.parts[:-1]:
                    nested = cursor.setdefault(part, {})
                    if not isinstance(nested, dict):
                        raise ValueError("输出路径重叠")
                    cursor = nested
                cursor[pointer.parts[-1]] = OutputValue.model_validate(value).root
            if (
                len(
                    json.dumps(
                        output, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                    ).encode()
                )
                > max_bytes
            ):
                raise ValueError("输出超过读取预算")
            return output
        except (ValidationError, ValueError, TypeError, JsonPointerException):
            raise DomainError(
                "RESULT_PROJECTION_UNAVAILABLE", "固定结果投影无法安全读取", 503
            ) from None


class BusinessResultProjection(BaseModel):
    """简化协议的新接受模式，不能由业务data覆盖，也不回填旧固定投影。"""

    model_config = ConfigDict(extra="forbid")
    version: Literal[2] = 2
    mode: Literal["business_result"] = "business_result"


class BusinessResult(RootModel[dict[str, JsonValue]]):
    """仅允许JSON业务result，不读取Run其他证据字段。"""


class BusinessResultReader:
    """显式版本化结果模式；旧leaves投影继续由ResultProjector处理。"""

    @staticmethod
    def is_business_mode(fixed: object) -> bool:
        """只有完整合法v2模式才生效；损坏新模式失败关闭，不猜测兼容。"""
        if not isinstance(fixed, dict) or fixed.get("mode") != "business_result":
            return False
        try:
            BusinessResultProjection.model_validate(fixed)
            return True
        except ValidationError:
            raise DomainError(
                "RESULT_PROJECTION_UNAVAILABLE", "固定结果模式无法安全读取", 503
            ) from None

    @staticmethod
    def read(result: object, fixed: object, max_bytes: int) -> dict[str, JsonValue]:
        """只读取已存业务result；JSON类型、有限深度和接受/当前较小字节预算均验证。"""
        try:
            BusinessResultProjection.model_validate(fixed)
            output = BusinessResult.model_validate(result).root
            pending: list[tuple[JsonValue, int]] = [(output, 0)]
            visited = 0
            while pending:
                value, depth = pending.pop()
                visited += 1
                if (
                    depth > ApplicationLimits.MAX_RESULT_DEPTH
                    or visited > ApplicationLimits.MAX_RESULT_NODES
                ):
                    raise ValueError("业务结果结构超过预算")
                if isinstance(value, dict):
                    pending.extend((child, depth + 1) for child in value.values())
                elif isinstance(value, list):
                    pending.extend((child, depth + 1) for child in value)
            encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            size = 0
            for chunk in encoder.iterencode(output):
                size += len(chunk.encode())
                if size > max_bytes:
                    raise ValueError("结果超过读取预算")
            return output
        except (ValidationError, ValueError, TypeError, RecursionError):
            raise DomainError(
                "RESULT_PROJECTION_UNAVAILABLE", "固定业务结果无法安全读取", 503
            ) from None
