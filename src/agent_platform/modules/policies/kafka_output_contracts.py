"""策略内的 Kafka JSON 消息映射契约，校验输出形状、取值路径与单次渲染预算。"""

import json
from functools import lru_cache
from typing import Final, Self

from jsonpointer import JsonPointer, JsonPointerException
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from agent_platform.modules.policies.output_values import (
    OutputLimits,
    OutputValue,
    validate_output_path,
)
from agent_platform.shared.json import canonical_json


class KafkaTemplateLimits:
    """静态模板预算独立于目标对实际消息的 max_bytes 限制。"""

    MAX_NODES: Final = 512
    MAX_DEPTH: Final = 16
    MAX_BYTES: Final = 64 * 1024
    SCHEMA_CACHE_SIZE: Final = 64
    PATH: Final = "$path"
    CASES: Final = "$cases"
    LITERAL: Final = "$literal"


@lru_cache(maxsize=KafkaTemplateLimits.SCHEMA_CACHE_SIZE)
def body_validator(schema_json: str) -> Draft202012Validator:
    """按完整 Schema 内容复用纯校验器，缓存不含运行数据和连接信息。"""
    from agent_platform.modules.policies.kafka_input_mapping import (
        KafkaInputError,
        MessageSchemaContract,
    )

    try:
        return MessageSchemaContract.validator(json.loads(schema_json))
    except KafkaInputError as error:
        path = error.diagnostics[0].schema_path
        raise ValueError(f"Kafka 正文 JSON Schema 无效：{path or '/'}") from None


class KafkaMessageHash(BaseModel):
    """将消息中一个子树的规范 JSON SHA-256 写到另一处明确的空字符串。"""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=1024)
    target: str = Field(min_length=1, max_length=1024)

    @field_validator("source", "target")
    @classmethod
    def validate_pointer(cls, value: str) -> str:
        try:
            parts = JsonPointer(value).parts
        except JsonPointerException:
            raise ValueError("摘要位置必须是有效 JSON Pointer") from None
        if len(parts) > KafkaTemplateLimits.MAX_DEPTH:
            raise ValueError("摘要位置超出模板深度限制")
        return value

    @model_validator(mode="after")
    def independent_paths(self) -> Self:
        source, target = JsonPointer(self.source).parts, JsonPointer(self.target).parts
        common = min(len(source), len(target))
        if source[:common] == target[:common]:
            raise ValueError("摘要来源和写入位置必须位于两个独立子树")
        return self


class KafkaOutputMapping(BaseModel):
    """固定 Kafka key 和正文。普通 JSON 表示消息结构，带 $ 的对象表示受限取值操作。"""

    model_config = ConfigDict(extra="forbid")
    key: OutputValue
    body: dict[str, JsonValue]
    body_schema: dict[str, JsonValue]
    sha256: KafkaMessageHash | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_template(self) -> Self:
        """保存前验证所有分支；消息正文的顶层字段由策略声明。"""
        limits = KafkaTemplateLimits
        if self.key.path is None and (
            self.key.literal is None
            or isinstance(self.key.literal, (list, dict))
            or self.key.literal == ""
            or len(str(self.key.literal).encode()) > OutputLimits.MAX_KEY_BYTES
        ):
            raise ValueError("Kafka 固定消息键须为非空、有界的标量")
        body_validator(canonical_json(self.body_schema))
        if len(canonical_json(self.body).encode()) > limits.MAX_BYTES:
            raise ValueError("Kafka 消息模板超过字节预算")
        pending: list[tuple[JsonValue, int, bool]] = [(self.body, 0, False)]
        nodes = 0
        while pending:
            node, depth, literal = pending.pop()
            nodes += 1
            if nodes > limits.MAX_NODES or depth > limits.MAX_DEPTH:
                raise ValueError("Kafka 消息模板超过节点或深度预算")
            if isinstance(node, list):
                pending.extend((child, depth + 1, literal) for child in node)
            elif isinstance(node, dict):
                if literal or not any(name.startswith("$") for name in node):
                    pending.extend((child, depth + 1, literal) for child in node.values())
                    continue
                if set(node) == {limits.LITERAL}:
                    pending.append((node[limits.LITERAL], depth + 1, True))
                    continue
                if set(node) - {limits.PATH, limits.CASES} or not isinstance(
                    node.get(limits.PATH), str
                ):
                    raise ValueError("映射节点只支持 $path、$path 配合 $cases 或单独的 $literal")
                validate_output_path(str(node[limits.PATH]))
                if limits.CASES in node:
                    cases = node[limits.CASES]
                    if not isinstance(cases, dict) or not cases:
                        raise ValueError("$cases 必须声明至少一个字符串分支")
                    pending.extend((child, depth + 1, False) for child in cases.values())
        if self.sha256 is not None:
            try:
                if JsonPointer(self.sha256.target).resolve(self.body) != "":
                    raise ValueError("摘要写入位置须在正文模板中预留空字符串")
            except (JsonPointerException, IndexError, TypeError):
                raise ValueError("正文模板缺少摘要写入位置") from None
        return self
