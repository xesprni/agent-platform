"""Kafka 与 Redis 投递共享的字段绑定和预算，固定值与路径保持既有序列化契约。"""

import re
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, JsonValue, model_serializer, model_validator


class OutputLimits:
    """结果协议固定上限，防止模板或映射造成无界工作。"""

    MAX_TARGETS: Final = 20
    MAX_TEMPLATE_BYTES: Final = 2048
    MAX_FIELDS: Final = 100
    MAX_KEY_BYTES: Final = 1024
    DEFAULT_TTL_SECONDS: Final = 604800
    PATH: Final = re.compile(r"^(source|result|event)(?:\.[A-Za-z0-9_-]+|\[\d+\])*$")
    PLACEHOLDER: Final = re.compile(r"\{([^{}]+)\}")


def validate_output_path(path: str) -> str:
    """只允许有限点分路径和数组下标；不能访问 Python 属性或执行表达式。"""
    if len(path) > OutputLimits.MAX_TEMPLATE_BYTES or not OutputLimits.PATH.fullmatch(path):
        raise ValueError("映射路径须以 source/result/event 开头，只能使用点分字段或数字下标")
    return path


def validate_output_template(template: str) -> str:
    """检查所有花括号占位符，保留字符串常量部分。"""
    if len(template.encode()) > OutputLimits.MAX_TEMPLATE_BYTES:
        raise ValueError("输出模板超过字节限制")
    for path in OutputLimits.PLACEHOLDER.findall(template):
        validate_output_path(path)
    remaining = OutputLimits.PLACEHOLDER.sub("", template)
    if "{" in remaining or "}" in remaining:
        raise ValueError("输出模板占位符不完整")
    return template


class OutputValue(BaseModel):
    """固定值和路径二选一；literal 的 null 是有效值，不等于未提供。"""

    model_config = ConfigDict(extra="forbid")
    path: str | None = None
    literal: JsonValue = None

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.path is not None) == ("literal" in self.model_fields_set):
            raise ValueError("映射必须且只能提供 path 或 literal")
        if self.path is not None:
            validate_output_path(self.path)
        return self

    @model_serializer
    def as_contract(self) -> dict[str, JsonValue]:
        """避免序列化默认 literal=null 后再次校验误认为两种绑定同时存在。"""
        return {"path": self.path} if self.path is not None else {"literal": self.literal}
