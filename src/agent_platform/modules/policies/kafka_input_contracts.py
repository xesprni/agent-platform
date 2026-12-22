"""Kafka 输入映射的固定子契约；来源快照、字段路径与诊断不承载可信身份。"""

from typing import Final, Literal

from jsonpointer import JsonPointer, JsonPointerException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator


class KafkaInputLimits:
    """消息结构与映射的有限预算；字节预算均以 UTF-8 计算。"""

    MAX_SCHEMA_BYTES: Final = 64 * 1024
    MAX_DEPTH: Final = 16
    MAX_FIELDS: Final = 512
    MAX_PATH_LENGTH: Final = 1024
    MAX_DATA_FIELDS: Final = 128
    MAX_ENTRIES: Final = 100
    MAX_PREVIEW_BYTES: Final = 256 * 1024
    MAX_DIAGNOSTICS: Final = 20
    MAX_EVIDENCE_BYTES: Final = 32 * 1024
    MAX_DIAGNOSTIC_BYTES: Final = 24 * 1024
    RESERVED_FIELDS: Final = frozenset(
        {"request_id", "business_id", "scenario", "subject_id", "event_time", "data"}
    )


class KafkaInputModel(BaseModel):
    """拒绝未知字段，避免用户配置被静默解释为另一含义。"""

    model_config = ConfigDict(extra="forbid")


def validate_pointer(value: str, *, allow_root: bool) -> str:
    """只接受有界 JSON Pointer；根路径仅供业务对象整体选取。"""
    if len(value) > KafkaInputLimits.MAX_PATH_LENGTH or (not value and not allow_root):
        raise ValueError("消息字段路径为空或超出长度限制")
    try:
        pointer = JsonPointer(value)
    except JsonPointerException as error:
        raise ValueError("消息字段路径必须为 JSON Pointer") from error
    if len(pointer.parts) > KafkaInputLimits.MAX_DEPTH or any(
        part == "-" or part == "*" or (part.startswith("-") and part[1:].isdigit())
        for part in pointer.parts
    ):
        raise ValueError("消息字段路径不支持追加、负下标或通配符")
    return value


class KafkaRequestMapping(KafkaInputModel):
    """四个必填业务协议字段的显式来源，场景由可信触发器决定。"""

    request_id: str = Field(min_length=1, max_length=KafkaInputLimits.MAX_PATH_LENGTH)
    business_id: str = Field(min_length=1, max_length=KafkaInputLimits.MAX_PATH_LENGTH)
    subject_id: str = Field(min_length=1, max_length=KafkaInputLimits.MAX_PATH_LENGTH)
    event_time: str = Field(min_length=1, max_length=KafkaInputLimits.MAX_PATH_LENGTH)

    @field_validator("request_id", "business_id", "subject_id", "event_time")
    @classmethod
    def pointer(cls, value: str) -> str:
        """协议字段不能使用整个消息作为值。"""
        return validate_pointer(value, allow_root=False)


class KafkaInputEntry(KafkaInputModel):
    """一个触发器对应一个发布映射；Schema 快照由应用服务核验来源。"""

    trigger_id: str = Field(min_length=1, max_length=36)
    source_revision: int = Field(ge=1)
    source_schema: dict[str, JsonValue]
    source_schema_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    request: KafkaRequestMapping
    data: dict[str, str] = Field(default_factory=dict, max_length=KafkaInputLimits.MAX_DATA_FIELDS)
    cashier_withdraw_v1_site: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda value: value is None
    )

    @field_validator("data")
    @classmethod
    def data_paths(cls, value: dict[str, str]) -> dict[str, str]:
        """保留字段禁止覆盖；业务名称只能是可直接绑定的具名字段。"""
        import re

        for name, pointer in value.items():
            if name in KafkaInputLimits.RESERVED_FIELDS or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]{0,127}", name
            ):
                raise ValueError("业务字段名无效或与执行协议字段冲突")
            validate_pointer(pointer, allow_root=True)
        return value


class KafkaInputs(KafkaInputModel):
    """策略包内的显式版本化输入映射，不改变现有特征契约版本。"""

    schema_version: Literal[1]
    entries: list[KafkaInputEntry] = Field(min_length=1, max_length=KafkaInputLimits.MAX_ENTRIES)

    @classmethod
    def by_trigger(cls, raw: object) -> dict[str, KafkaInputEntry]:
        """按来源查找不可变版本的映射；没有声明的来源使用标准请求。"""
        if raw is None:
            return {}
        return {entry.trigger_id: entry for entry in cls.model_validate(raw).entries}

    @model_validator(mode="after")
    def unique_triggers(self) -> "KafkaInputs":
        """同策略内不能为同一触发器配置互相竞争的映射。"""
        if len({item.trigger_id for item in self.entries}) != len(self.entries):
            raise ValueError("同一触发器只能配置一份消息映射")
        return self


class KafkaInputDiagnostic(KafkaInputModel):
    """安全字段诊断；不保存验证器原始异常文本或消息值。"""

    code: str = Field(max_length=80)
    source_pointer: str | None = Field(default=None, max_length=KafkaInputLimits.MAX_PATH_LENGTH)
    target_field: str | None = Field(default=None, max_length=160)
    schema_path: str | None = Field(default=None, max_length=KafkaInputLimits.MAX_PATH_LENGTH)


class KafkaInputEvidence(KafkaInputModel):
    """当次接受尝试使用的版本事实；空字段表示尚未选定，不能推测。"""

    schema_version: Literal[1] = 1
    policy_version: int | None = None
    bundle_digest: str | None = None
    trigger_revision: int
    trigger_schema_digest: str | None = None
    mapping_digest: str | None = None
    diagnostics: list[KafkaInputDiagnostic] = Field(
        default_factory=list, max_length=KafkaInputLimits.MAX_DIAGNOSTICS
    )


class KafkaSchemaField(KafkaInputModel):
    """供画布选择的有限字段目录；数组本身可选，具体下标须明确配置。"""

    pointer: str
    label: str
    types: list[str]
    required: bool
    description: str | None = None
