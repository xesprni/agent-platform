"""按已发布策略冻结 Kafka key 和 JSON 正文。映射只读取固定运行的输入、有效结果和事件。"""

from copy import deepcopy
from dataclasses import dataclass

from jsonpointer import JsonPointer, JsonPointerException, set_pointer
from pydantic import JsonValue

from agent_platform.modules.deliveries.mapping import encode_value, resolve_value
from agent_platform.modules.policies.compiler import read_path
from agent_platform.modules.policies.kafka_output_contracts import (
    KafkaOutputMapping,
    KafkaTemplateLimits,
    body_validator,
)
from agent_platform.modules.policies.output_values import OutputLimits
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, digest
from agent_platform.shared.schemas import JsonObject


@dataclass(frozen=True, kw_only=True)
class FrozenKafkaMessage:
    """同一意图的分区键与正文同时持久化；确认丢失后仍向同一键重发相同字节。"""

    key: str
    body: JsonObject


class KafkaMessageProjection:
    """每条消息独占一个预算，逐字段计入 UTF-8 字节，限制多次引用大对象的放大。"""

    def __init__(self, context: JsonObject, max_bytes: int) -> None:
        self.context = context
        self.remaining = max_bytes

    def _charge(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise DomainError("PAYLOAD_TOO_LARGE", "Kafka 映射正文超出目标字节预算", 413)

    def _value(self, value: JsonValue) -> JsonValue:
        self._charge(len(canonical_json(value).encode()))
        return deepcopy(value) if isinstance(value, (dict, list)) else value

    def _object(self, fields: JsonObject) -> JsonObject:
        self._charge(2 + max(0, len(fields) - 1))
        result: JsonObject = {}
        for name, child in fields.items():
            self._charge(len(canonical_json(name).encode()) + 1)
            result[name] = self._render(child)
        return result

    def _render(self, node: JsonValue) -> JsonValue:
        if isinstance(node, list):
            self._charge(2 + max(0, len(node) - 1))
            return [self._render(child) for child in node]
        if not isinstance(node, dict):
            return self._value(node)
        if KafkaTemplateLimits.LITERAL in node:
            return self._value(node[KafkaTemplateLimits.LITERAL])
        path = node.get(KafkaTemplateLimits.PATH)
        if not isinstance(path, str):
            return self._object(node)
        try:
            value = read_path(self.context, path)
        except DomainError:
            raise DomainError("OUTPUT_FIELD_MISSING", "Kafka 映射引用的字段不存在") from None
        cases = node.get(KafkaTemplateLimits.CASES)
        if isinstance(cases, dict):
            if not isinstance(value, str) or value not in cases:
                raise DomainError("OUTPUT_CASE_MISSING", "Kafka 映射没有与该输入相符的分支")
            return self._render(cases[value])
        return self._value(value)

    def freeze(self, config: KafkaOutputMapping) -> FrozenKafkaMessage:
        """返回可直接发送的 key 和正文。缺字段、分支不匹配、摘要或预算错误只影响此目标。"""
        value = resolve_value(config.key, self.context)
        if value is None or isinstance(value, (dict, list)):
            raise DomainError("OUTPUT_KEY_TYPE", "Kafka 消息键须为非空标量")
        key = encode_value(value)
        if not key or len(key.encode()) > OutputLimits.MAX_KEY_BYTES:
            raise DomainError("OUTPUT_KEY_INVALID", "Kafka 消息键为空或超出字节限制")
        body = self._render(config.body)
        if not isinstance(body, dict):
            raise DomainError("OUTPUT_BODY_TYPE", "Kafka 正文模板须产生 JSON 对象")
        if config.sha256 is not None:
            try:
                source = JsonPointer(config.sha256.source).resolve(body)
                if JsonPointer(config.sha256.target).resolve(body) != "":
                    raise JsonPointerException("摘要位置不符合模板")
                checksum = digest(source)
                self._charge(len(checksum))
                body = set_pointer(body, config.sha256.target, checksum, inplace=False)
            except (JsonPointerException, IndexError, TypeError):
                raise DomainError(
                    "OUTPUT_HASH_INVALID", "Kafka 摘要路径在映射正文中不可用"
                ) from None
        if not body_validator(canonical_json(config.body_schema)).is_valid(body):
            raise DomainError(
                "OUTPUT_SCHEMA_MISMATCH", "Kafka 消息正文不符合此策略版本的 JSON Schema"
            )
        return FrozenKafkaMessage(key=key, body=body)
