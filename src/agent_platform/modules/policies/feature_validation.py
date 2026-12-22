"""特征发布预检：完整声明、类型单位连接与可信时间参数；不推断任意 SQL 口径。"""

from __future__ import annotations

import re
from typing import Final

from agent_platform.modules.policies.compiler import (
    canonical_json,
    diagnostic_label,
    validate_schema,
)
from agent_platform.modules.policies.feature_contracts import (
    FeatureContractLimits,
    FeatureDefinition,
)
from agent_platform.modules.policies.list_lookup import list_input_schema
from agent_platform.modules.policies.node_bindings import binding_variants
from agent_platform.modules.policies.schemas import (
    ConnectionSnapshot,
    DataOperation,
    JsonObject,
    NodeKind,
    PolicyBundle,
    QualityPolicy,
)
from agent_platform.shared.contracts import InputRejectedError


class FeatureValidationHints:
    """错误定位有界，只含配置字段名，不包含查询正文或源端值。"""

    MAX_FIELDS: Final = 10
    MAX_NAME_CHARS: Final = 80


def _field_hint(fields: set[str]) -> str:
    names = sorted(fields)
    return (
        "、".join(
            name[: FeatureValidationHints.MAX_NAME_CHARS]
            for name in names[: FeatureValidationHints.MAX_FIELDS]
        )
        or "无"
    )


def _metadata_hint(value: object) -> str:
    """单位和类型仅展示有界字符串；不序列化任意 schema 扩展或源端值。"""
    if isinstance(value, str):
        return diagnostic_label(value)
    if isinstance(value, list):
        return (
            "["
            + ", ".join(
                diagnostic_label(item)
                for item in value[: FeatureValidationHints.MAX_FIELDS]
                if isinstance(item, str)
            )
            + "]"
        )
    return "未声明"


def _reject(code: str, message: str) -> None:
    raise InputRejectedError(code, message)


def _quality(quality: QualityPolicy) -> None:
    if quality.max_age_seconds is not None or quality.watermark_path or quality.require_watermark:
        _reject("FEATURE_QUALITY_CONFLICT", "v2 特征质量必须使用逐字段声明")


def node_features(bundle: PolicyBundle, node_id: str) -> dict[str, FeatureDefinition]:
    """定位同包节点的有效特征声明，不读取最新操作。"""
    node = next(item for item in bundle.graph.nodes if item.id == node_id)
    if node.kind == NodeKind.DATA:
        return bundle.operations[node.config.operation_ref or ""].features
    return node.config.features


def _declarations(
    features: dict[str, FeatureDefinition], keys: set[str], schema: JsonObject, *, path: str
) -> None:
    if not features or set(features) != keys:
        _reject(
            "FEATURE_DECLARATION_MISSING",
            f"{path}：每个命名输出必须且只能有一份特征声明；"
            f"缺少声明（{len(keys - set(features))}）：{_field_hint(keys - set(features))}；"
            f"多余声明（{len(set(features) - keys)}）：{_field_hint(set(features) - keys)}。"
            "逐项补齐 features，并保持键名与 outputs/expressions 一致；不要删除业务输出来绕过校验",
        )
    if schema:
        _reject("FEATURE_SCHEMA_CONFLICT", "v2 特征输出类型只由 features 生成")
    if len(features) > FeatureContractLimits.MAX_FIELDS:
        _reject("FEATURE_LIMIT_EXCEEDED", "单节点特征数量超过预算")
    for name, definition in features.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
            _reject("FEATURE_NAME_INVALID", "特征名称必须为有界标识符")
        if (
            len(canonical_json(definition.value_schema).encode())
            > FeatureContractLimits.MAX_SCHEMA_BYTES
        ):
            _reject("FEATURE_SCHEMA_TOO_LARGE", "单字段类型声明超过容量预算")
        validate_schema(definition.value_schema)


def validate_operation_features(
    operation: DataOperation, connection: ConnectionSnapshot, *, path: str = "operation.features"
) -> None:
    """单操作逐字段预检；path指向特征声明，诊断只引用相邻配置路径，不读取外部值。"""
    _declarations(operation.features, set(operation.outputs), operation.output_schema, path=path)
    _quality(operation.quality)
    operation_path = path.removesuffix(".features")
    parameters_path = f"{operation_path}.time_parameters"
    for definition in operation.features.values():
        if definition.temporal.kind != "source":
            _reject("FEATURE_SOURCE_REQUIRED", "外部特征必须声明来源时间路径")
    for name, parameter in operation.time_parameters.items():
        parameter_path = f"{parameters_path}[{diagnostic_label(name)}]"
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
            _reject(
                "FEATURE_TIME_PARAMETER_INVALID",
                f"{parameter_path}：时间参数名必须为最多64字符的字母/数字/下划线标识符，且不能以数字开头",
            )
        parameter_feature = operation.features.get(parameter.feature)
        if parameter_feature is None:
            _reject(
                "FEATURE_TIME_PARAMETER_INVALID",
                f"{parameter_path}.feature：引用未声明特征 {diagnostic_label(parameter.feature)}；须引用 {path} 中的命名字段",
            )
        elif parameter_feature.window.kind != "rolling" and parameter.value != "as_of_time":
            _reject(
                "FEATURE_TIME_PARAMETER_INVALID",
                f"{parameter_path}.value：特征 {diagnostic_label(parameter.feature)} 未声明滚动窗口，不能引用 {diagnostic_label(parameter.value)}；无窗口特征只支持 as_of_time",
            )
    for name, definition in operation.features.items():
        if definition.window.kind == "rolling":
            declared = {
                item.value for item in operation.time_parameters.values() if item.feature == name
            }
            missing = {"window_start", "window_end"} - declared
            if missing:
                _reject(
                    "FEATURE_TIME_PARAMETER_MISSING",
                    f"{path}[{diagnostic_label(name)}].window：滚动窗口必须向来源传递起止参数；"
                    f"{parameters_path} 缺少引用该特征的参数值：{_field_hint(missing)}",
                )
    if connection.kind in {"sql", "doris", "postgresql", "sqlserver", "clickhouse", "starrocks"}:
        from sqlglot import exp

        from agent_platform.adapters.connectors.sql import validate_read_query

        placeholders = {
            item.name
            for item in validate_read_query(
                operation.query or "",
                dialect={
                    "postgresql": "postgres",
                    "sqlserver": "tsql",
                    "clickhouse": "clickhouse",
                }.get(connection.kind, "mysql"),
            ).find_all(exp.Placeholder)
        }
        unused = set(operation.time_parameters) - placeholders
        if unused:
            _reject(
                "FEATURE_TIME_PARAMETER_UNUSED",
                f"{operation_path}.query：SQL 未绑定 {parameters_path} 声明的时间参数；"
                f"缺少命名占位符（{len(unused)}）：{_field_hint(unused)}。"
                "按声明的时间口径使用 :参数名 绑定；不要删除时间约束绕过校验",
            )


def validate_feature_contracts(bundle: PolicyBundle) -> None:
    """当前契约在外部取数之前拒绝不完整声明和不可执行口径。"""
    count = 0
    for operation_ref, operation in bundle.operations.items():
        validate_operation_features(
            operation,
            bundle.connections[operation.connection_ref],
            path=f"operations[{diagnostic_label(operation_ref)}].features",
        )
        count += len(operation.features)
    for node in bundle.graph.nodes:
        if node.kind == NodeKind.FEATURE:
            _declarations(
                node.config.features,
                set(node.config.expressions),
                node.config.output_schema,
                path=f"graph.nodes.{node.id[: FeatureValidationHints.MAX_NAME_CHARS]}.features",
            )
            _quality(node.config.quality)
            count += len(node.config.features)
            for definition in node.config.features.values():
                temporal = definition.temporal
                if temporal.kind == "source":
                    _reject("FEATURE_DERIVATION_REQUIRED", "派生特征不能伪装来源响应")
                if temporal.kind == "constant" and node.bindings:
                    _reject("FEATURE_CONSTANT_HAS_INPUT", "常量特征不能有绑定")
                if temporal.kind == "derived" and (
                    len(temporal.from_bindings) != len(set(temporal.from_bindings))
                    or set(temporal.from_bindings) != set(node.bindings)
                ):
                    _reject("FEATURE_LINEAGE_MISMATCH", "派生来源必须精确包含全部输入绑定")
        elif node.config.features:
            _reject("FEATURE_OWNER_INVALID", "仅 Feature 节点可直接声明特征")
        node_path = f"graph.nodes[{diagnostic_label(node.id)}]"
        schema_path = f"{node_path}.config.input_schema"
        target_schema = node.config.input_schema
        if node.kind == NodeKind.DATA:
            operation = bundle.operations[node.config.operation_ref or ""]
            target_schema = operation.input_schema
            schema_path = (
                f"operations[{diagnostic_label(node.config.operation_ref or '')}].input_schema"
            )
            conflicts = set(node.bindings) & set(operation.time_parameters)
            if conflicts:
                _reject(
                    "FEATURE_TIME_PARAMETER_CONFLICT",
                    f"{node_path}.bindings：普通输入不能覆盖 operations[{diagnostic_label(node.config.operation_ref or '')}].time_parameters 的可信时间参数；"
                    f"冲突参数（{len(conflicts)}）：{_field_hint(conflicts)}",
                )
            if node.config.output_schema:
                _reject("FEATURE_SCHEMA_CONFLICT", "数据节点输出类型由操作特征统一生成")
            _quality(node.config.quality)
        elif node.kind == NodeKind.LIST_LOOKUP:
            target_schema = list_input_schema(bundle.list_bindings[node.config.list_ref or ""])
            schema_path = (
                f"list_bindings[{diagnostic_label(node.config.list_ref or '')}]的生成输入类型"
            )
        if node.kind == NodeKind.MERGE:
            target_schema = node.config.output_schema
            schema_path = f"{node_path}.config.output_schema"
        inherited = node.config.inherit_input_from
        variants = binding_variants(node)
        if inherited is not None:
            # 继承仍消费全部已声明特征，校验类型、单位与可空性。
            variants = ({name: f"nodes.{inherited}.{name}" for name in node_features(bundle, inherited)},)
        for bindings in variants:
            properties = target_schema.get("properties", {})
            for name, binding in bindings.items():
                binding_path = f"{node_path}.bindings[{diagnostic_label(name)}]"
                property_path = f"{schema_path}.properties[{diagnostic_label(name)}]"
                target = properties.get(name, {}) if isinstance(properties, dict) else {}
                target = target if isinstance(target, dict) else {}
                source: FeatureDefinition | None = None
                if binding.startswith("nodes."):
                    _, source_id, *path = binding.split(".")
                    features = node_features(bundle, source_id)
                    if features:
                        if len(path) != 1 or path[0] not in features:
                            _reject(
                                "FEATURE_BINDING_UNDECLARED",
                                f"{binding_path}：特征绑定必须指向命名字段",
                            )
                        source = features[path[0]]
                if node.kind == NodeKind.FEATURE and source is None:
                    _reject(
                        "FEATURE_BINDING_UNDECLARED", f"{binding_path}：派生输入必须来自已声明特征"
                    )
                if source is not None:
                    # 名单匹配键是严格类型的标识值，不声明历史特征量纲；普通特征消费者仍须校验单位。
                    if (
                        node.kind != NodeKind.LIST_LOOKUP
                        and target.get(FeatureContractLimits.UNIT_KEY) != source.unit
                    ):
                        _reject(
                            "FEATURE_UNIT_MISMATCH",
                            f"{binding_path}：{property_path}.{FeatureContractLimits.UNIT_KEY} "
                            f"须与来源单位 {_metadata_hint(source.unit)} 一致；当前为 {_metadata_hint(target.get(FeatureContractLimits.UNIT_KEY))}。"
                            "按来源口径补齐消费声明，不要改变源单位或移除特征链路绕过校验",
                        )
                    target_type = target.get("type")
                    accepted = target_type if isinstance(target_type, list) else [target_type]
                    source_type = source.value_schema["type"]
                    if source_type not in accepted and not (
                        source_type == "integer" and "number" in accepted
                    ):
                        _reject(
                            "FEATURE_TYPE_MISMATCH",
                            f"{binding_path}：{property_path}.type 与来源类型 {_metadata_hint(source_type)} 不兼容；"
                            f"当前消费类型 {_metadata_hint(target_type)}，仅允许整数来源拓宽为 number",
                        )
                    if source.missing == "allow_null" and "null" not in accepted:
                        _reject(
                            "FEATURE_NULLABILITY_MISMATCH",
                            f"{binding_path}：来源允许缺失，{property_path}.type 必须包含 null；"
                            f"当前消费类型 {_metadata_hint(target_type)}",
                        )
                elif binding.startswith("request.") and FeatureContractLimits.UNIT_KEY in target:
                    current: JsonObject = bundle.input_schema
                    for part in binding.removeprefix("request.").split("."):
                        props = current.get("properties", {})
                        child = props.get(part) if isinstance(props, dict) else None
                        current = child if isinstance(child, dict) else {}
                    if (
                        current.get(FeatureContractLimits.UNIT_KEY)
                        != target[FeatureContractLimits.UNIT_KEY]
                    ):
                        _reject(
                            "FEATURE_UNIT_MISMATCH",
                            f"{binding_path}：{property_path}.{FeatureContractLimits.UNIT_KEY} "
                            f"须与请求来源 {diagnostic_label(binding)} 的单位 {_metadata_hint(current.get(FeatureContractLimits.UNIT_KEY))} 一致；"
                            f"当前消费单位 {_metadata_hint(target[FeatureContractLimits.UNIT_KEY])}",
                        )
    if count > FeatureContractLimits.MAX_BUNDLE_FIELDS:
        _reject("FEATURE_LIMIT_EXCEEDED", "包内特征总量超过预算")
