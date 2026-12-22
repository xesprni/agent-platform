"""有界 Kafka Schema 校验与纯输入映射；不访问 Broker、数据库或执行策略。"""

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Final

from jsonpointer import JsonPointer, JsonPointerException
from jsonschema import Draft202012Validator, FormatChecker, SchemaError
from pydantic import JsonValue, TypeAdapter, ValidationError

from agent_platform.modules.policies.cashier_withdraw import CashierWithdrawOrder, InvalidOrderField
from agent_platform.modules.policies.kafka_input_contracts import (
    KafkaInputDiagnostic,
    KafkaInputEntry,
    KafkaInputEvidence,
    KafkaInputLimits,
    KafkaRequestMapping,
    KafkaSchemaField,
)
from agent_platform.modules.runs.schemas import (
    EvaluationCommand,
    EvaluationRequestId,
    EvaluationSubjectId,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, digest


class KafkaInputError(DomainError):
    """携带安全字段诊断的永久输入拒绝，不带消息原文。"""

    def __init__(self, code: str, diagnostics: list[KafkaInputDiagnostic]) -> None:
        super().__init__(code, "Kafka 消息结构或字段映射不符合约定", 422)
        self.diagnostics: list[KafkaInputDiagnostic] = []
        used_bytes = 0
        for diagnostic in diagnostics[: KafkaInputLimits.MAX_DIAGNOSTICS]:
            used_bytes += len(diagnostic.model_dump_json().encode("utf-8"))
            if used_bytes > KafkaInputLimits.MAX_DIAGNOSTIC_BYTES:
                break
            self.diagnostics.append(diagnostic)


def _pointer(parts: Iterable[str | int]) -> str:
    """只对有界内部路径生成公开诊断，不回显消息值。"""
    return JsonPointer.from_parts([str(part) for part in parts]).path[
        : KafkaInputLimits.MAX_PATH_LENGTH
    ]


def _date_time(value: object) -> bool:
    if not isinstance(value, str):
        return True
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return "T" in value and parsed.tzinfo is not None
    except ValueError:
        return False


class MessageSchemaContract:
    """有限 JSON Schema 2020-12 子集；拒绝引用/正则等不可控解释行为。"""

    KEYWORDS: Final = frozenset(
        {
            "$schema",
            "type",
            "properties",
            "required",
            "additionalProperties",
            "items",
            "enum",
            "const",
            "minimum",
            "maximum",
            "exclusiveMinimum",
            "exclusiveMaximum",
            "multipleOf",
            "minLength",
            "maxLength",
            "minItems",
            "maxItems",
            "title",
            "description",
            "format",
        }
    )
    TYPES: Final = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})

    @classmethod
    def validate(cls, schema: dict[str, JsonValue]) -> None:
        """验证结构和预算；错误只返回 Schema 路径，不包含输入值。"""
        try:
            if len(canonical_json(schema).encode("utf-8")) > KafkaInputLimits.MAX_SCHEMA_BYTES:
                raise ValueError("超出预算")
            if schema.get("type") != "object":
                raise ValueError("根必须是对象")
            pending: list[tuple[dict[str, JsonValue], list[str], int]] = [(schema, [], 0)]
            fields = 0
            while pending:
                node, parts, depth = pending.pop()
                if len(JsonPointer.from_parts(parts).path) > KafkaInputLimits.MAX_PATH_LENGTH:
                    raise ValueError("字段路径超限")
                if depth > KafkaInputLimits.MAX_DEPTH:
                    raise ValueError("深度超限")
                for key in node:
                    if key not in cls.KEYWORDS:
                        raise KafkaInputError(
                            "INVALID_KAFKA_SCHEMA",
                            [
                                KafkaInputDiagnostic(
                                    code="INVALID_KAFKA_SCHEMA", schema_path=_pointer([*parts, key])
                                )
                            ],
                        )
                types = node.get("type")
                allowed_types = types if isinstance(types, list) else [types]
                if not allowed_types or any(
                    not isinstance(kind, str) or kind not in cls.TYPES for kind in allowed_types
                ):
                    raise ValueError("类型必须明确")
                if (
                    "$schema" in node
                    and node["$schema"] != "https://json-schema.org/draft/2020-12/schema"
                ):
                    raise ValueError("Schema版本不支持")
                if "format" in node and node["format"] != "date-time":
                    raise ValueError("格式不支持")
                if "additionalProperties" in node and not isinstance(
                    node["additionalProperties"], bool
                ):
                    raise ValueError("额外字段只能使用布尔开关")
                properties = node.get("properties", {})
                if not isinstance(properties, dict):
                    raise ValueError("属性结构错误")
                fields += len(properties)
                if fields > KafkaInputLimits.MAX_FIELDS:
                    raise ValueError("字段数量超限")
                for name, child in properties.items():
                    if not isinstance(child, dict):
                        raise ValueError("字段声明必须是对象")
                    pending.append((child, [*parts, "properties", name], depth + 1))
                if "items" in node:
                    items = node["items"]
                    if not isinstance(items, dict):
                        raise ValueError("数组元素须为明确类型")
                    pending.append((items, [*parts, "items"], depth + 1))
            Draft202012Validator.check_schema(schema)
        except KafkaInputError:
            raise
        except (ValueError, TypeError, RecursionError, SchemaError):
            raise KafkaInputError(
                "INVALID_KAFKA_SCHEMA",
                [KafkaInputDiagnostic(code="INVALID_KAFKA_SCHEMA", schema_path="")],
            ) from None

    @classmethod
    def validator(cls, schema: dict[str, JsonValue]) -> Draft202012Validator:
        """输入与输出共用同一有界 Schema 及日期格式校验器。"""
        cls.validate(schema)
        checker = FormatChecker(formats=[])
        checker.checks("date-time")(_date_time)
        return Draft202012Validator(schema, format_checker=checker)

    @classmethod
    def validate_value(cls, schema: dict[str, JsonValue], value: JsonValue) -> None:
        """验证有限声明；至多收集20条安全诊断，不使用错误message回显原文。"""
        errors = []
        for error in cls.validator(schema).iter_errors(value):
            errors.append(
                KafkaInputDiagnostic(
                    code="KAFKA_SCHEMA_MISMATCH",
                    source_pointer=_pointer(error.absolute_path),
                    schema_path=_pointer(error.absolute_schema_path),
                )
            )
            if len(errors) >= KafkaInputLimits.MAX_DIAGNOSTICS:
                break
        if errors:
            raise KafkaInputError("KAFKA_SCHEMA_MISMATCH", errors)

    @classmethod
    def catalog(cls, schema: dict[str, JsonValue]) -> list[KafkaSchemaField]:
        """返回有界对象字段目录；数组不推测存在的元素数量。"""
        cls.validate(schema)
        result: list[KafkaSchemaField] = []
        pending: list[tuple[dict[str, JsonValue], list[str], bool]] = [(schema, [], True)]
        while pending:
            node, parts, required = pending.pop()
            declared = node.get("type")
            types = (
                [item for item in declared if isinstance(item, str)]
                if isinstance(declared, list)
                else [declared]
                if isinstance(declared, str)
                else []
            )
            description = node.get("description")
            result.append(
                KafkaSchemaField(
                    pointer=_pointer(parts),
                    label=".".join(parts) or "完整消息",
                    types=types,
                    required=required,
                    description=description if isinstance(description, str) else None,
                )
            )
            properties = node.get("properties", {})
            required_names = node.get("required", [])
            if isinstance(properties, dict):
                for name, child in reversed(list(properties.items())):
                    if isinstance(child, dict):
                        pending.append(
                            (
                                child,
                                [*parts, name],
                                required
                                and isinstance(required_names, list)
                                and name in required_names,
                            )
                        )
        return result

    @classmethod
    def at_pointer(cls, schema: dict[str, JsonValue], pointer: str) -> dict[str, JsonValue]:
        """只解析已声明属性和数组元素类型，不将additionalProperties当作字段声明。"""
        current = schema
        for part in JsonPointer(pointer).parts:
            types = current.get("type")
            if types == "array" or (isinstance(types, list) and "array" in types):
                if not part.isdigit() or (len(part) > 1 and part.startswith("0")):
                    raise ValueError("数组下标无效")
                child = current.get("items")
            else:
                properties = current.get("properties")
                child = properties.get(part) if isinstance(properties, dict) else None
            if not isinstance(child, dict):
                raise ValueError("来源字段未在Schema声明")
            current = child
        return current


class KafkaInputMapper:
    """无状态解释固定映射；返回统一评估请求，之后复用RunService接受链路。"""

    _identity = TypeAdapter(tuple[EvaluationRequestId, EvaluationSubjectId])

    @classmethod
    def evaluation(
        cls,
        mapping: KafkaInputEntry | None,
        sample: dict[str, JsonValue],
        scenario: str,
        evidence: KafkaInputEvidence,
        *,
        raw_value: bytes | None = None,
    ) -> EvaluationCommand:
        """按实际选定的版本解释完整消息，保留本次使用的映射摘要。"""
        if mapping is not None:
            evidence.mapping_digest = digest(mapping.model_dump(mode="json"))
            return cls.map(mapping, sample, scenario, raw_value=raw_value)
        try:
            return EvaluationCommand.model_validate({**sample, "scenario": scenario})
        except ValidationError:
            raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息不是有效评估请求") from None

    @staticmethod
    def identity_paths(mapping: KafkaInputEntry | None) -> tuple[str, str, str | None]:
        """灰度两端必须采用相同的身份路径、站点及 Long 解释方式。"""
        if mapping is None:
            return "/request_id", "/subject_id", None
        return (
            mapping.request.request_id,
            mapping.request.subject_id,
            mapping.cashier_withdraw_v1_site,
        )

    @classmethod
    def routing_identity(
        cls, mapping: KafkaInputEntry | None, sample: dict[str, JsonValue]
    ) -> tuple[str, str]:
        """选版前只提取幂等键和主体；其余字段由选定版本解释和校验。"""
        if mapping is None:
            request_id, subject_id = sample.get("request_id"), sample.get("subject_id")
        else:
            request_id = cls._read(sample, mapping.request.request_id, "request_id")
            subject_id = cls._read(sample, mapping.request.subject_id, "subject_id")
            if mapping.cashier_withdraw_v1_site is not None:
                try:
                    subject_id = CashierWithdrawOrder.subject(
                        sample, mapping.cashier_withdraw_v1_site
                    )
                except InvalidOrderField as error:
                    raise cls._order_error(error) from None
        try:
            return cls._identity.validate_python((request_id, subject_id), strict=True)
        except ValidationError as error:
            if mapping is None:
                raise DomainError("INVALID_KAFKA_PAYLOAD", "Kafka 消息不是有效评估请求") from None
            invalid = {item["loc"] for item in error.errors(include_input=False)}
            raise KafkaInputError(
                "KAFKA_MAPPING_TYPE_MISMATCH",
                [
                    KafkaInputDiagnostic(code="KAFKA_MAPPING_TYPE_MISMATCH", target_field=field)
                    for index, field in enumerate(("request_id", "subject_id"))
                    if (index,) in invalid
                ],
            ) from None

    @staticmethod
    def _order_error(error: InvalidOrderField) -> KafkaInputError:
        return KafkaInputError(
            "KAFKA_MAPPING_TYPE_MISMATCH",
            [KafkaInputDiagnostic(code="KAFKA_MAPPING_TYPE_MISMATCH", source_pointer=f"/{error}")],
        )

    @staticmethod
    def validate_mapping(mapping: KafkaInputEntry) -> None:
        """发布前核对Schema摘要和可证明的路径/元字段类型。"""
        MessageSchemaContract.validate(mapping.source_schema)
        if digest(mapping.source_schema) != mapping.source_schema_digest:
            raise KafkaInputError("KAFKA_MAPPING_SOURCE_UNAVAILABLE", [])
        if mapping.cashier_withdraw_v1_site is not None:
            if mapping.data or mapping.request.model_dump() != CashierWithdrawOrder.REQUEST:
                raise KafkaInputError(
                    "KAFKA_MAPPING_TYPE_MISMATCH",
                    [
                        KafkaInputDiagnostic(
                            code="KAFKA_MAPPING_TYPE_MISMATCH", target_field="request"
                        )
                    ],
                )
            for field, expected in {
                "siteId": {"string"},
                "orderId": {"string"},
                "userId": {"integer", "string"},
                "createTime": {"string", "integer", "number"},
            }.items():
                try:
                    declared = MessageSchemaContract.at_pointer(mapping.source_schema, f"/{field}")[
                        "type"
                    ]
                    types = set(declared) if isinstance(declared, list) else {declared}
                    if not (types & expected) or types - expected - {"null"}:
                        raise ValueError
                except (ValueError, KeyError):
                    raise KafkaInputMapper._order_error(InvalidOrderField(field)) from None
            return
        for target, pointer in {**mapping.request.model_dump(), **mapping.data}.items():
            try:
                schema = MessageSchemaContract.at_pointer(mapping.source_schema, pointer)
                if target in KafkaRequestMapping.model_fields and schema.get("type") != "string":
                    raise ValueError("协议字段要求非空字符串类型")
            except (ValueError, JsonPointerException):
                raise KafkaInputError(
                    "KAFKA_MAPPING_TYPE_MISMATCH",
                    [
                        KafkaInputDiagnostic(
                            code="KAFKA_MAPPING_TYPE_MISMATCH",
                            source_pointer=pointer,
                            target_field=target,
                        )
                    ],
                ) from None

    @classmethod
    def map(
        cls,
        mapping: KafkaInputEntry,
        sample: dict[str, JsonValue],
        scenario: str,
        *,
        raw_value: bytes | None = None,
    ) -> EvaluationCommand:
        """先校验固定Schema再逐字段读取；不补默认值、不回退协议、不改变输入。"""
        try:
            canonical_json(sample).encode("utf-8")
        except (ValueError, RecursionError):
            raise KafkaInputError(
                "INVALID_KAFKA_PAYLOAD", [KafkaInputDiagnostic(code="INVALID_KAFKA_PAYLOAD")]
            ) from None
        cls.validate_mapping(mapping)
        MessageSchemaContract.validate_value(mapping.source_schema, sample)
        values: dict[str, JsonValue] = {"scenario": scenario}
        if mapping.cashier_withdraw_v1_site is not None:
            # Schema 验证保留 JSON 数值类型；订单转换从同一原文字节读取十进制字面量。
            order = json.loads(raw_value, parse_float=str) if raw_value is not None else sample
            try:
                values.update(
                    request_id=order.get("orderId"),
                    business_id=order.get("orderId"),
                    subject_id=CashierWithdrawOrder.subject(
                        order, mapping.cashier_withdraw_v1_site
                    ),
                    event_time=CashierWithdrawOrder.event_time(order),
                    data={"wallet_order": CashierWithdrawOrder.context(order)},
                )
            except InvalidOrderField as error:
                raise cls._order_error(error) from None
        else:
            for target, pointer in mapping.request.model_dump().items():
                values[target] = cls._read(sample, pointer, target)
            values["data"] = {
                target: cls._read(sample, pointer, f"data.{target}")
                for target, pointer in mapping.data.items()
            }
        try:
            # Pydantic事件时间保留既有UTC归一化，但元字段不接受数字等自动转换。
            for name in KafkaRequestMapping.model_fields:
                if not isinstance(values[name], str):
                    raise KafkaInputError(
                        "KAFKA_MAPPING_TYPE_MISMATCH",
                        [
                            KafkaInputDiagnostic(
                                code="KAFKA_MAPPING_TYPE_MISMATCH", target_field=name
                            )
                        ],
                    )
            return EvaluationCommand.model_validate(values)
        except ValidationError as error:
            raise KafkaInputError(
                "KAFKA_MAPPING_TYPE_MISMATCH",
                [
                    KafkaInputDiagnostic(
                        code="KAFKA_MAPPING_TYPE_MISMATCH",
                        target_field=".".join(str(part) for part in item["loc"])[:160],
                    )
                    for item in error.errors(include_input=False)[
                        : KafkaInputLimits.MAX_DIAGNOSTICS
                    ]
                ],
            ) from None

    @staticmethod
    def _read(sample: dict[str, JsonValue], pointer: str, target: str) -> JsonValue:
        try:
            return JsonPointer(pointer).resolve(sample)
        except (JsonPointerException, IndexError, KeyError, TypeError):
            raise KafkaInputError(
                "KAFKA_MAPPING_PATH_MISSING",
                [
                    KafkaInputDiagnostic(
                        code="KAFKA_MAPPING_PATH_MISSING",
                        source_pointer=pointer,
                        target_field=target,
                    )
                ],
            ) from None

    @staticmethod
    def inputs(command: EvaluationCommand) -> dict[str, JsonValue]:
        """构造与RunService相同的规范化输入；业务data仍保留完整副本。"""
        return {**command.data, **command.model_dump(mode="json")}

    @classmethod
    def validate_inputs(
        cls, command: EvaluationCommand, schema: dict[str, JsonValue], mapping: KafkaInputEntry
    ) -> None:
        """对已发布或已校验的策略输入类型生成安全定位，禁止回显消息值。

        输入Schema合法性与资源预算由编译/预览入口负责；这里只执行边界校验。
        对业务对象内部错误，来源定位保留到已选择字段，目标保留完整实例路径。
        """
        diagnostics: list[KafkaInputDiagnostic] = []
        for error in Draft202012Validator(schema).iter_errors(cls.inputs(command)):
            parts = list(error.absolute_path)
            target = str(parts[0]) if parts else ""
            if target == "data" and len(parts) > 1:
                source_pointer = mapping.data.get(str(parts[1]))
            elif target in KafkaRequestMapping.model_fields:
                source_pointer = mapping.request.model_dump().get(target)
            else:
                source_pointer = mapping.data.get(target)
            diagnostics.append(
                KafkaInputDiagnostic(
                    code="TYPE_MISMATCH",
                    source_pointer=source_pointer,
                    target_field=".".join(str(part) for part in parts)[:160],
                    schema_path=_pointer(error.absolute_schema_path),
                )
            )
            if len(diagnostics) >= KafkaInputLimits.MAX_DIAGNOSTICS:
                break
        if diagnostics:
            raise KafkaInputError("TYPE_MISMATCH", diagnostics)
