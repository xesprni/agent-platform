"""消息字段条件的有限解释器；调试与真实接收共用，不执行脚本或访问外部系统。"""

import json
import math
from enum import StrEnum
from typing import Final, Literal

from jsonpointer import JsonPointer, JsonPointerException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class RouteOperator(StrEnum):
    EQ = "EQ"
    NE = "NE"
    GT = "GT"
    GTE = "GTE"
    LT = "LT"
    LTE = "LTE"
    IN = "IN"
    CONTAINS = "CONTAINS"
    EXISTS = "EXISTS"


class MessageCondition(BaseModel):
    """路径为 JSON Pointer，比较值保持 JSON 类型，不隐式将数字转换成字符串。"""

    model_config = ConfigDict(extra="forbid")
    pointer: str = Field(min_length=1, max_length=256, pattern=r"^/")
    operator: RouteOperator
    value: JsonValue = None

    @model_validator(mode="after")
    def bounded_value(self) -> "MessageCondition":
        try:
            JsonPointer(self.pointer)
        except JsonPointerException as error:
            raise ValueError("字段路径需要有效 JSON Pointer") from error
        self.pointer.encode("utf-8")
        if len(json.dumps(self.value, allow_nan=False, ensure_ascii=False).encode()) > 4096:
            raise ValueError("条件值超过4096字节")
        if self.operator == RouteOperator.IN:
            if not isinstance(self.value, list) or not 1 <= len(self.value) <= 64:
                raise ValueError("属于集合需要1至64个值")
            values = self.value
        else:
            values = [self.value]
        if any(isinstance(value, (dict, list)) for value in values):
            raise ValueError("条件只支持标量比较")
        if self.operator in {
            RouteOperator.GT,
            RouteOperator.GTE,
            RouteOperator.LT,
            RouteOperator.LTE,
        }:
            if type(self.value) not in (int, float):
                raise ValueError("大小比较需要数字")
        if self.operator == RouteOperator.EXISTS and type(self.value) is not bool:
            raise ValueError("存在条件需要布尔值")
        return self


class MessageRoutingRule(BaseModel):
    """未配置条件表示匹配全部；条件组最多16项，禁止空组造成静默全匹配。"""

    model_config = ConfigDict(extra="forbid")
    mode: Literal["ALL", "ANY"] = "ALL"
    conditions: list[MessageCondition] = Field(min_length=1, max_length=16)


class MessageRouteMatcher:
    """缺失字段仅满足“不存在”；布尔与数字不混同，非法 JSON 不命中条件。"""

    MAX_SAMPLE_BYTES: Final = 1_048_576
    MISSING: Final = object()

    @staticmethod
    def equal(left: object, right: object) -> bool:
        if type(left) is bool or type(right) is bool:
            return type(left) is type(right) and left == right
        return left == right

    @classmethod
    def condition(cls, value: JsonValue, condition: MessageCondition) -> bool:
        try:
            actual = JsonPointer(condition.pointer).resolve(value, default=cls.MISSING)
        except JsonPointerException:
            actual = cls.MISSING
        if condition.operator == RouteOperator.EXISTS:
            return (actual is not cls.MISSING) == condition.value
        if actual is cls.MISSING:
            return False
        expected = condition.value
        match condition.operator:
            case RouteOperator.EQ:
                return cls.equal(actual, expected)
            case RouteOperator.NE:
                return not cls.equal(actual, expected)
            case RouteOperator.IN:
                return isinstance(expected, list) and any(
                    cls.equal(actual, item) for item in expected
                )
            case RouteOperator.CONTAINS:
                if isinstance(actual, str) and isinstance(expected, str):
                    return expected in actual
                return isinstance(actual, list) and any(
                    cls.equal(item, expected) for item in actual
                )
            case _:
                if (
                    isinstance(actual, bool)
                    or isinstance(expected, bool)
                    or not isinstance(actual, (int, float))
                    or not isinstance(expected, (int, float))
                ):
                    return False
                if (isinstance(actual, float) and not math.isfinite(actual)) or (
                    isinstance(expected, float) and not math.isfinite(expected)
                ):
                    return False
                return {
                    RouteOperator.GT: actual > expected,
                    RouteOperator.GTE: actual >= expected,
                    RouteOperator.LT: actual < expected,
                    RouteOperator.LTE: actual <= expected,
                }[condition.operator]

    @classmethod
    def matches(cls, value: JsonValue, rule: MessageRoutingRule | None) -> bool:
        if rule is None:
            return True
        results = (cls.condition(value, condition) for condition in rule.conditions)
        return all(results) if rule.mode == "ALL" else any(results)

    @classmethod
    def parse(cls, raw: bytes | None, maximum: int = MAX_SAMPLE_BYTES) -> JsonValue:
        """相同解释规则用于预览与消费；拒绝重复键、非有限数值和过大输入。"""
        if raw is None or len(raw) > maximum:
            raise ValueError("消息不是有界 JSON")

        def unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
            result: dict[str, JsonValue] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("消息存在重复键")
                result[key] = value
            return result

        def invalid(value: str) -> JsonValue:
            raise ValueError("消息存在非有限值")

        def finite(value: str) -> float:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("消息存在非有限值")
            return number

        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid, parse_float=finite)
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value
