"""v2 特征声明及持久证据；只表达包内契约，不建立独立特征目录。

声明随不可变策略固定。时间路径读取来源 JSON，不能把采集时刻冒充历史可用时刻。
输出 schema 由声明生成；仅当前契约可执行，旧包历史不补全单位、窗口或缺失事实。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, model_validator


class FeatureContractLimits:
    """字段与时间预算；时间单位秒，集合上限在编译时同时检查。"""

    MAX_SCHEMA_BYTES: Final = 16 * 1024
    MAX_VALIDATORS: Final = 256
    MAX_FIELDS: Final = 128
    MAX_BUNDLE_FIELDS: Final = 1024
    MAX_SECONDS: Final = 31536000
    UNIT_KEY: Final = "x-feature-unit"


class FeatureModel(BaseModel):
    """拒绝拼错配置，防止可见表单字段并未参与执行。"""

    model_config = ConfigDict(extra="forbid")


class NoWindow(FeatureModel):
    """无统计窗口不代表无限历史。"""

    kind: Literal["none"]


class RollingWindow(FeatureModel):
    """UTC 半开窗口 [as_of-offset-duration, as_of-offset)。"""

    kind: Literal["rolling"]
    duration_seconds: int = Field(gt=0, le=FeatureContractLimits.MAX_SECONDS)
    end_offset_seconds: int = Field(default=0, ge=0, le=FeatureContractLimits.MAX_SECONDS)


class BoundedFreshness(FeatureModel):
    """以固定接受时刻与完整水位之差判断新鲜度。"""

    kind: Literal["bounded"]
    max_age_seconds: int = Field(ge=0, le=FeatureContractLimits.MAX_SECONDS)


class ConstantFreshness(FeatureModel):
    """只允许无输入的常量，无来源时间可伪造。"""

    kind: Literal["not_applicable"]


Path = Annotated[str, Field(min_length=1, max_length=256)]


class SourceFeatureTime(FeatureModel):
    """时间路径针对原始响应，窗口边界必须有来源的实际证据。"""

    kind: Literal["source"]
    event_time_path: Path
    available_at_path: Path
    watermark_path: Path
    window_start_path: Path | None = None
    window_end_path: Path | None = None


class DerivedFeatureTime(FeatureModel):
    """保守使用全部绑定作为来源，不用表达式字符串扫描推断依赖。"""

    kind: Literal["derived"]
    from_bindings: list[str] = Field(min_length=1, max_length=FeatureContractLimits.MAX_FIELDS)


class ConstantFeatureTime(FeatureModel):
    """没有绑定的纯常量；所有来源时间保持空。"""

    kind: Literal["constant"]


class FeatureDefinition(FeatureModel):
    """一个命名输出的类型、量纲、统计口径与质量政策。"""

    value_schema: dict[str, JsonValue]
    unit: str = Field(pattern=r"^[A-Za-z0-9_./%-]{1,64}$")
    window: Annotated[NoWindow | RollingWindow, Field(discriminator="kind")]
    missing: Literal["fail", "allow_null"]
    freshness: Annotated[BoundedFreshness | ConstantFreshness, Field(discriminator="kind")]
    temporal: Annotated[
        SourceFeatureTime | DerivedFeatureTime | ConstantFeatureTime, Field(discriminator="kind")
    ]

    @model_validator(mode="after")
    def validate_contract(self) -> FeatureDefinition:
        """不接受含糊类型、无时间来源的过期豁免及缺少响应边界的窗口。"""
        kind = self.value_schema.get("type")
        if kind not in ("string", "integer", "number", "boolean", "object", "array"):
            raise ValueError("特征必须声明单一非 null 基础类型；可空性使用缺失策略")
        if kind in ("boolean", "object", "array") and self.unit != "1":
            raise ValueError("布尔或结构化特征单位必须为 1")
        if self.temporal.kind == "constant":
            if self.window.kind != "none" or self.freshness.kind != "not_applicable":
                raise ValueError("常量只能使用无窗口与不适用新鲜度")
        elif self.freshness.kind != "bounded":
            raise ValueError("有来源特征必须配置有界新鲜度")
        if self.temporal.kind == "source":
            paths = (self.temporal.window_start_path, self.temporal.window_end_path)
            if self.window.kind == "rolling" and not all(paths):
                raise ValueError("滚动窗口需要来源返回起止边界")
            if self.window.kind == "none" and any(paths):
                raise ValueError("无窗口特征不能声明统计边界路径")
        return self


class TemporalParameter(FeatureModel):
    """可信执行时间注入外部源参数；同名用户绑定必须拒绝。"""

    feature: str
    value: Literal["as_of_time", "window_start", "window_end"]


class FeatureDefinitionRef(FeatureModel):
    """采集/计算当时的固定身份，回放不能将其改写成当前候选。"""

    owner_kind: Literal["operation", "node"]
    owner_ref: str
    feature_name: str
    bundle_digest: str
    contract_digest: str


class FeatureEvidence(FeatureModel):
    """字段证据；consumable 与质量状态分离，允许 null 不代表数据完整。"""

    definition_ref: FeatureDefinitionRef
    value_schema_digest: str
    unit: str
    # 旧证据缺省未知，不能从空时间倒推出常量，也不回写历史快照。
    temporal_kind: Literal["source", "derived", "constant"] | None = None
    status: Literal["OK", "MISSING", "STALE", "ERROR"]
    reason_code: str | None = None
    consumable: bool
    degraded: bool = False
    as_of_time: AwareDatetime
    captured_at: AwareDatetime
    event_time: AwareDatetime | None = None
    available_at: AwareDatetime | None = None
    source_watermark: AwareDatetime | None = None
    expected_window_start: AwareDatetime | None = None
    expected_window_end: AwareDatetime | None = None
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    computed_at: AwareDatetime | None = None
    source_refs: list[FeatureDefinitionRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_quality(self) -> FeatureEvidence:
        """持久字段不能用可消费标志掩盖质量失败。"""
        if self.status in {"STALE", "ERROR"} and self.consumable:
            raise ValueError("失败质量不能消费")
        if self.status == "MISSING" and not self.degraded:
            raise ValueError("缺失必须保留降级事实")
        return self


def window_bounds(
    definition: FeatureDefinition, as_of: datetime
) -> tuple[datetime | None, datetime | None]:
    """由可信接受时刻计算边界，offset 不改变知识可用截止。"""
    if definition.window.kind == "none":
        return None, None
    end = as_of - timedelta(seconds=definition.window.end_offset_seconds)
    return end - timedelta(seconds=definition.window.duration_seconds), end


def feature_schema(definition: FeatureDefinition) -> dict[str, JsonValue]:
    """单字段有效 schema；保留原约束，可空通过外包 anyOf 表达。"""
    schema = definition.value_schema.copy()
    if definition.missing == "allow_null":
        # 内部引用仍在本字段文档内解析；校验实际非空值时使用原 value_schema。
        schema = {
            "$defs": {"value": schema},
            "anyOf": [{"$ref": "#/$defs/value"}, {"type": "null"}],
        }
        schema["$defs"] = {"value": _relocate_references(definition.value_schema, "#/$defs/value")}
    schema[FeatureContractLimits.UNIT_KEY] = definition.unit
    return schema


def feature_output_schema(features: dict[str, FeatureDefinition]) -> dict[str, JsonValue]:
    """执行计划中的闭合输出结构，不写回固定 bundle。"""
    return {
        "type": "object",
        "properties": {
            name: _relocate_references(feature_schema(item), "#/properties/" + name)
            for name, item in features.items()
        },
        "required": list(features),
        "additionalProperties": False,
    }


def _relocate_references(schema: dict[str, JsonValue], prefix: str) -> dict[str, JsonValue]:
    """组合独立字段 schema 时移动本地 JSON Pointer，避免 $defs 指向别的字段。"""

    def move(value: JsonValue) -> JsonValue:
        if isinstance(value, list):
            return [move(item) for item in value]
        if isinstance(value, dict):
            return {
                key: prefix + item[1:]
                if key in {"$ref", "$dynamicRef"}
                and isinstance(item, str)
                and (item == "#" or item.startswith("#/"))
                else move(item)
                for key, item in value.items()
            }
        return value

    return {
        key: move(value)
        if key not in {"$ref", "$dynamicRef"}
        else prefix + value[1:]
        if isinstance(value, str) and (value == "#" or value.startswith("#/"))
        else value
        for key, value in schema.items()
    }
