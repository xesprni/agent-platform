"""发布前验证图依赖、类型声明、资源预算以及纯 ZEN 文件的可加载性。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from dataclasses import field as cache_field
from functools import lru_cache
from typing import Final

import zen
from jsonschema import Draft202012Validator, SchemaError, ValidationError
from pydantic import JsonValue
from pydantic import ValidationError as ModelValidationError

from agent_platform.modules.lists.keys import definition_digest
from agent_platform.modules.policies.contract_version import require_current_policy
from agent_platform.modules.policies.control_flow import (
    ControlFlowCompiler,
    ControlFlowError,
    ControlFlowPlan,
)
from agent_platform.modules.policies.jdm_contract import JdmContract
from agent_platform.modules.policies.list_lookup import list_input_schema, list_output_schema
from agent_platform.modules.policies.node_bindings import binding_variants
from agent_platform.modules.policies.schemas import JsonObject, NodeKind, PolicyBundle
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER


class CompilerLimits:
    """编译资源的固定防护上限；运行额度另由可信配置提供。"""

    COMPILER_VERSION: Final = 1
    PLAN_CACHE_SIZE: Final = 64
    VALIDATOR_CACHE_SIZE: Final = 512
    MAX_BUNDLE_BYTES: Final = 4 * 1024 * 1024
    MAX_RULE_NODES: Final = 1024
    MAX_EXPRESSION_LENGTH: Final = 8192
    MAX_SCHEMA_DEPTH: Final = 32
    MAX_DIAGNOSTIC_KEY_CHARS: Final = 80


def diagnostic_label(key: str) -> str:
    """只展示有界配置键或类型/单位元数据并转义控制字符，不暴露表达式或引擎异常正文。"""
    bounded = key[: CompilerLimits.MAX_DIAGNOSTIC_KEY_CHARS]
    if len(key) > CompilerLimits.MAX_DIAGNOSTIC_KEY_CHARS:
        bounded += "…"
    return json.dumps(bounded, ensure_ascii=False)


def canonical_json(value: object) -> str:
    """稳定序列化，拒绝 NaN/Infinity，摘要与持久化使用相同表示。"""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def content_digest(value: object) -> str:
    """生成固定内容摘要，不使用易泄漏低熵凭据的日志记录。"""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def read_path(value: JsonValue, path: str) -> JsonValue:
    """按点分路径读取 JSON；数组下标支持 rows.0.x 与 rows[0].x。"""
    parts = re.sub(r"\[(\d+)\]", r".\1", path).split(".") if path else []
    current = value
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise DomainError("INPUT_MISSING", f"缺少输入路径：{path}")
    return current


def validate_schema(schema: JsonObject) -> None:
    """验证 JSON Schema，并禁止外部引用，避免校验隐式访问网络或文件。"""

    def inspect(value: JsonValue, depth: int = 0) -> None:
        if depth > CompilerLimits.MAX_SCHEMA_DEPTH:
            raise InputRejectedError("SCHEMA_TOO_DEEP", "类型声明嵌套过深")
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"$ref", "$dynamicRef"} and (
                    not isinstance(child, str) or not child.startswith("#")
                ):
                    raise InputRejectedError("EXTERNAL_SCHEMA_REF", "类型声明不允许外部引用")
                inspect(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                inspect(child, depth + 1)

    inspect(schema)
    try:
        Draft202012Validator.check_schema(schema)
        _validator(canonical_json(schema))
    except SchemaError as error:
        raise InputRejectedError("INVALID_SCHEMA", "无效的 JSON Schema") from error


@lru_cache(maxsize=CompilerLimits.VALIDATOR_CACHE_SIZE)
def _validator(serialized: str) -> Draft202012Validator:
    """只保存脱离调用方的 Schema，不缓存执行值、身份或权限。"""
    return Draft202012Validator(json.loads(serialized))


def validate_value(value: JsonValue, schema: JsonObject) -> None:
    """验证实际边界类型；错误消息不包含敏感原始值。"""
    try:
        _validator(canonical_json(schema)).validate(value)
    except ValidationError as error:
        path = ".".join(str(part) for part in error.absolute_path)
        raise DomainError("TYPE_MISMATCH", f"数据不符合类型声明：{path or '$'}") from error


@dataclass(frozen=True)
class PreparedPlan:
    """固定原始身份与规范化执行内容分离，读取均返回独立对象。

    bundle_digest 对应 snapshot_json，不因新增默认字段变化；execution_digest
    对应 bundle_json，仅作执行缓存标识，不能替代运行/审核的历史摘要。
    """

    bundle_json: str
    bundle_digest: str
    snapshot_json: str
    execution_digest: str
    levels: tuple[tuple[str, ...], ...]
    output_node: str
    dependencies: tuple[tuple[str, tuple[str, ...]], ...]
    control_flow: ControlFlowPlan = ControlFlowPlan()

    @property
    def bundle(self) -> PolicyBundle:
        """隔离调用方修改，避免共享缓存版本被原地污染。"""
        return PolicyBundle.model_validate_json(self.bundle_json)

    @property
    def snapshot(self) -> JsonObject:
        """复制未经默认值扩展的原始快照，供身份和消费证据使用。"""
        return JSON_OBJECT_ADAPTER.validate_json(self.snapshot_json)


@dataclass(frozen=True)
class _SnapshotKey:
    """仅版本与已复算摘要参与哈希；序列化正文用于未命中时的首次编译。"""

    version: int
    digest: str
    serialized: str = cache_field(compare=False, repr=False)


class PolicyCompiler:
    """同步执行有限规模预检；调用者负责冻结候选、权限审核和最终发布 CAS。"""

    def compile_snapshot(
        self, snapshot: JsonObject, expected_digest: str | None = None
    ) -> PreparedPlan:
        """完整预检固定快照并保留原始身份，不回写调用方或历史数据。

        expected_digest 来自已接受运行；不一致时在任何外部取数前拒绝。
        序列化字符串隔离后续输入修改；当前格式默认值仅影响执行内容。
        """
        require_current_policy(snapshot)
        serialized = canonical_json(snapshot)
        if len(serialized.encode()) > CompilerLimits.MAX_BUNDLE_BYTES:
            raise InputRejectedError("BUNDLE_TOO_LARGE", "策略包超过大小限制")
        original_digest = hashlib.sha256(serialized.encode()).hexdigest()
        if expected_digest is not None and original_digest != expected_digest:
            raise DomainError("BUNDLE_DIGEST_MISMATCH", "固定策略快照与摘要不一致")
        return self._compile_fixed(
            _SnapshotKey(CompilerLimits.COMPILER_VERSION, original_digest, serialized)
        )

    @staticmethod
    @lru_cache(maxsize=CompilerLimits.PLAN_CACHE_SIZE)
    def _compile_fixed(key: _SnapshotKey) -> PreparedPlan:
        """同内容跨运行共享不可变计划。每次调用仍先验证原始摘要。"""
        serialized = key.serialized
        try:
            bundle = PolicyBundle.model_validate_json(serialized)
        except ModelValidationError as error:
            raise InputValidation.rejected(
                error, code="INVALID_POLICY_INPUT", message="候选结构尚不完整"
            ) from None
        plan = PolicyCompiler().compile(bundle)
        return replace(plan, snapshot_json=serialized, bundle_digest=key.digest)

    def compile(self, bundle: PolicyBundle) -> PreparedPlan:
        """返回稳定计划；无环、引用、表达式及规则错误均阻止发布。"""
        serialized = canonical_json(bundle.model_dump(mode="json"))
        if len(serialized.encode()) > CompilerLimits.MAX_BUNDLE_BYTES:
            raise InputRejectedError("BUNDLE_TOO_LARGE", "策略包超过大小限制")
        if bundle.kafka_inputs is not None:
            from agent_platform.modules.policies.kafka_input_mapping import KafkaInputMapper

            for mapping in bundle.kafka_inputs.entries:
                KafkaInputMapper.validate_mapping(mapping)
        from agent_platform.modules.policies.llm.validation import validate_llm_bundle

        validate_llm_bundle(bundle)
        from agent_platform.modules.workflows.validation import validate_workflow_bundle

        validate_workflow_bundle(bundle)
        validate_schema(bundle.input_schema)
        validate_schema(bundle.output_schema)
        if bundle.fallback is not None:
            from agent_platform.modules.policies.fallback_validation import validate_fallback_output

            validate_fallback_output(bundle.fallback, bundle.output_schema)
        output_ids = [output.id for output in bundle.outputs]
        if len(output_ids) != len(set(output_ids)):
            raise InputRejectedError("DUPLICATE_OUTPUT", "结果输出 ID 不能重复")
        for output in bundle.outputs:
            if output.destination_id is not None:
                continue
            if output.kind == "mysql":
                continue
            connection = bundle.connections.get(output.connection_ref or "")
            if connection is None or connection.kind != (
                "http" if output.kind == "websocket" else output.kind
            ):
                raise InputRejectedError(
                    "OUTPUT_CONNECTION_MISMATCH", "结果输出缺少匹配类型的固定连接"
                )
        nodes = {node.id: node for node in bundle.graph.nodes}
        if len(nodes) != len(bundle.graph.nodes):
            raise InputRejectedError("DUPLICATE_NODE", "节点 ID 不能重复")
        outputs = [node.id for node in nodes.values() if node.kind == NodeKind.OUTPUT]
        if len(outputs) != 1:
            raise InputRejectedError("OUTPUT_COUNT", "策略必须且只能有一个输出节点")
        ControlFlowCompiler.validate_config(bundle)
        dependencies: dict[str, set[str]] = {key: set() for key in nodes}
        for edge in bundle.graph.edges:
            if edge.source not in nodes or edge.target not in nodes:
                raise InputRejectedError("UNKNOWN_NODE", "连线引用不存在的节点")
            dependencies[edge.target].add(edge.source)
        for node in nodes.values():
            # 保留旧协议供历史读取，任何新校验或运行均不得继续使用已下线能力。
            if node.kind == NodeKind.LIST_LOOKUP or node.config.list_ref is not None:
                raise InputRejectedError(
                    "LIST_FEATURE_REMOVED", "名单功能已移除，请删除名单节点并重新编排"
                )
            validate_schema(node.config.input_schema)
            validate_schema(node.config.output_schema)
            inherited = node.config.inherit_input_from
            if inherited is not None:
                if node.kind != NodeKind.RULESET or inherited not in nodes or inherited == node.id:
                    raise InputRejectedError(
                        "INVALID_INHERITED_INPUT", "规则集继承模式必须选择有效的上游节点"
                    )
                dependencies[node.id].add(inherited)
            for bindings in binding_variants(node):
                for name, binding in bindings.items():
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                        raise InputRejectedError("INVALID_BINDING", "绑定名称必须是标识符")
                    parts = binding.split(".")
                    if parts[0] == "nodes" and len(parts) >= 2 and parts[1] in nodes:
                        dependencies[node.id].add(parts[1])
                    elif parts[0] != "request" or len(parts) < 2:
                        raise InputRejectedError("INVALID_BINDING", f"无效输入绑定：{binding}")
            if node.config.merge is not None:
                branch_ref = node.config.merge.branch_ref
                if branch_ref not in nodes or nodes[branch_ref].kind != NodeKind.BRANCH:
                    raise InputRejectedError(
                        ControlFlowError.UNKNOWN_BRANCH, f"节点 {node.id} 缺少配对条件分支"
                    )
                dependencies[node.id].add(branch_ref)
            if node.config.branch is not None:
                for case in node.config.branch.cases:
                    self._validate_expression(
                        case.condition,
                        path=f"graph.nodes[{diagnostic_label(node.id)}].config.branch.cases[{diagnostic_label(case.id)}].condition",
                    )
            if node.kind == NodeKind.DATA and node.config.operation_ref not in bundle.operations:
                raise InputRejectedError("UNKNOWN_OPERATION", f"节点 {node.id} 缺少固定操作")
            if node.kind == NodeKind.LIST_LOOKUP:
                quality = node.config.quality
                if (
                    quality.max_age_seconds is not None
                    or quality.watermark_path
                    or quality.require_watermark
                ):
                    raise InputRejectedError(
                        "LIST_QUALITY_CONFLICT", "实时名单不使用历史特征水位或最大年龄"
                    )
                list_binding = bundle.list_bindings.get(node.config.list_ref or "")
                if list_binding is None:
                    raise InputRejectedError(
                        "UNKNOWN_LIST_BINDING", f"节点 {node.id} 缺少固定名单契约"
                    )
                if (
                    definition_digest(list_binding.kind, list_binding)
                    != list_binding.contract_digest
                ):
                    raise DomainError("LIST_CONTRACT_MISMATCH", "名单字段契约与摘要不一致")
                if set(node.bindings) != set(list_binding.match_fields):
                    raise InputRejectedError(
                        "LIST_KEY_INCOMPLETE", "名单节点必须且只能绑定全部匹配字段"
                    )
                if node.config.input_schema and node.config.input_schema != list_input_schema(
                    list_binding
                ):
                    raise InputRejectedError(
                        "LIST_SCHEMA_CONFLICT", "名单输入类型由固定字段定义生成"
                    )
                if node.config.output_schema and node.config.output_schema != list_output_schema(
                    list_binding
                ):
                    raise InputRejectedError(
                        "LIST_SCHEMA_CONFLICT", "名单输出类型由固定字段定义生成"
                    )
            elif node.config.list_ref is not None:
                raise InputRejectedError("LIST_OWNER_INVALID", "只有名单查询节点可以引用名单")
            if node.kind == NodeKind.RULESET and node.config.rule_ref not in bundle.rules:
                raise InputRejectedError("UNKNOWN_RULE", f"节点 {node.id} 缺少固定规则")
            if node.kind in {NodeKind.FEATURE, NodeKind.AGGREGATE} and not node.config.expressions:
                raise InputRejectedError("MISSING_EXPRESSION", f"节点 {node.id} 必须配置表达式")
            node_path = f"graph.nodes[{diagnostic_label(node.id)}].config"
            for field, expression in node.config.expressions.items():
                self._validate_expression(
                    expression, path=f"{node_path}.expressions[{diagnostic_label(field)}]"
                )
            if node.config.when is not None:
                self._validate_expression(node.config.when, path=f"{node_path}.when")
        for operation in bundle.operations.values():
            connection = bundle.connections.get(operation.connection_ref)
            if connection is None:
                raise InputRejectedError("UNKNOWN_CONNECTION", "操作引用不存在的连接版本")
            from agent_platform.modules.policies.data_operation_validation import (
                validate_data_operation,
            )

            validate_data_operation(operation, connection)
        from agent_platform.modules.policies.feature_validation import validate_feature_contracts

        validate_feature_contracts(bundle)
        self._validate_binding_types(bundle)
        self._validate_rules(bundle)
        levels: list[tuple[str, ...]] = []
        remaining = {key: set(value) for key, value in dependencies.items()}
        while remaining:
            ready = tuple(sorted(key for key, value in remaining.items() if not value))
            if not ready:
                raise InputRejectedError("CYCLIC_GRAPH", "策略图存在循环依赖")
            levels.append(ready)
            for key in ready:
                del remaining[key]
            for value in remaining.values():
                value.difference_update(ready)
        # 所有节点必须影响输出，避免发布看似连接、实际从不消费的旁路规则。
        ancestors: set[str] = set()
        pending = [outputs[0]]
        while pending:
            key = pending.pop()
            if key not in ancestors:
                ancestors.add(key)
                pending.extend(dependencies[key])
        if ancestors != set(nodes):
            raise InputRejectedError("DISCONNECTED_NODE", "存在不参与最终输出的节点")
        control_flow = ControlFlowCompiler().compile(bundle, dependencies, levels)
        execution_digest = hashlib.sha256(serialized.encode()).hexdigest()
        return PreparedPlan(
            bundle_json=serialized,
            bundle_digest=execution_digest,
            snapshot_json=serialized,
            execution_digest=execution_digest,
            levels=tuple(levels),
            output_node=outputs[0],
            control_flow=control_flow,
            dependencies=tuple(
                (key, tuple(sorted(value))) for key, value in sorted(dependencies.items())
            ),
        )

    @staticmethod
    def _validate_binding_types(bundle: PolicyBundle) -> None:
        """已有明确类型声明时拒绝不兼容连线；无声明字段由运行时边界继续验证。"""
        nodes = {node.id: node for node in bundle.graph.nodes}

        def schema_at(schema: JsonObject, path: str) -> JsonObject:
            current = schema
            for part in re.sub(r"\[(\d+)\]", r".\1", path).split("."):
                if part.isdigit():
                    child = current.get("items", {})
                else:
                    properties = current.get("properties", {})
                    child = properties.get(part, {}) if isinstance(properties, dict) else {}
                    if not child and current.get("additionalProperties") is False:
                        raise InputRejectedError(
                            "INVALID_BINDING_PATH", f"类型声明中不存在字段：{path}"
                        )
                current = child if isinstance(child, dict) else {}
            return current

        for node in nodes.values():
            if node.config.inherit_input_from is not None:
                # 完整对象可以含动态字段，运行时用实际输出校验整个输入 Schema。
                continue
            target_schema = node.config.input_schema
            if node.kind == NodeKind.DATA:
                target_schema = bundle.operations[node.config.operation_ref or ""].input_schema
            elif node.kind == NodeKind.LIST_LOOKUP:
                target_schema = list_input_schema(bundle.list_bindings[node.config.list_ref or ""])
            # 汇合输入与输出是同一个选中映射，所有候选都要满足两侧类型约束。
            # 单位透传由输出契约保证，不能要求可省略的 input_schema 重复声明单位。
            target_schemas = [(target_schema, True)]
            if node.kind == NodeKind.MERGE:
                target_schemas = [
                    (node.config.input_schema, False),
                    (node.config.output_schema, True),
                ]
            for target_schema, validate_units in target_schemas:
                for bindings in binding_variants(node):
                    required = target_schema.get("required", [])
                    supplied = set(bindings)
                    if node.kind == NodeKind.DATA:
                        supplied.update(
                            bundle.operations[node.config.operation_ref or ""].time_parameters
                        )
                    if isinstance(required, list) and any(
                        name not in supplied for name in required
                    ):
                        raise InputRejectedError(
                            "MISSING_BINDING", f"节点 {node.id} 缺少必需输入绑定"
                        )
                    for name, binding in bindings.items():
                        source_is_list = False
                        source_is_merge = False
                        if binding.startswith("request."):
                            source = schema_at(
                                bundle.input_schema, binding.removeprefix("request.")
                            )
                        else:
                            _, source_id, *parts = binding.split(".")
                            source_node = nodes[source_id]
                            source_is_list = source_node.kind == NodeKind.LIST_LOOKUP
                            source_is_merge = source_node.kind == NodeKind.MERGE
                            source_schema = source_node.config.output_schema
                            if source_node.kind == NodeKind.DATA:
                                source_schema = bundle.operations[
                                    source_node.config.operation_ref or ""
                                ].output_schema
                            elif source_node.kind == NodeKind.LIST_LOOKUP:
                                source_schema = list_output_schema(
                                    bundle.list_bindings[source_node.config.list_ref or ""]
                                )
                            if source_node.kind == NodeKind.LLM:
                                from agent_platform.modules.policies.llm.validation import (
                                    llm_output_schema,
                                )

                                source_schema = llm_output_schema(source_node)
                            from agent_platform.modules.policies.feature_contracts import (
                                feature_output_schema,
                            )
                            from agent_platform.modules.policies.feature_validation import (
                                node_features,
                            )

                            features = node_features(bundle, source_id)
                            if features:
                                source_schema = feature_output_schema(features)
                            source = (
                                schema_at(source_schema, ".".join(parts))
                                if parts
                                else source_schema
                            )
                        target = schema_at(target_schema, name)
                        if node.kind == NodeKind.KNOWLEDGE and name == "query":
                            target = {"type": "string"}

                        source_type, target_type = source.get("type"), target.get("type")
                        if (
                            validate_units
                            and node.kind != NodeKind.LIST_LOOKUP
                            and (source_is_merge or node.kind == NodeKind.MERGE)
                            and source.get("x-feature-unit") is not None
                            and source.get("x-feature-unit") != target.get("x-feature-unit")
                        ):
                            raise InputRejectedError(
                                "FEATURE_UNIT_MISMATCH",
                                f"节点 {node.id} 的 {name} 必须保留来源单位",
                            )
                        if (
                            source_is_list
                            or source_is_merge
                            or node.kind in {NodeKind.LIST_LOOKUP, NodeKind.MERGE}
                        ):
                            source_types = (
                                source_type if isinstance(source_type, list) else [source_type]
                            )
                            accepted_types = (
                                target_type if isinstance(target_type, list) else [target_type]
                            )
                            if target_type is not None and any(
                                kind == "null" and kind not in accepted_types
                                for kind in source_types
                            ):
                                raise InputRejectedError(
                                    "BINDING_NULLABILITY_MISMATCH", "可空来源需要声明可空消费类型"
                                )
                            if (
                                source_type is not None
                                and target_type is not None
                                and any(
                                    kind not in accepted_types
                                    and not (kind == "integer" and "number" in accepted_types)
                                    for kind in source_types
                                )
                            ):
                                raise InputRejectedError(
                                    "BINDING_TYPE_MISMATCH", f"节点 {node.id} 的 {name} 类型不匹配"
                                )
                        if isinstance(source_type, str) and isinstance(target_type, str):
                            if source_type != target_type and (source_type, target_type) != (
                                "integer",
                                "number",
                            ):
                                raise InputRejectedError(
                                    "BINDING_TYPE_MISMATCH", f"节点 {node.id} 的 {name} 类型不匹配"
                                )

    @staticmethod
    def _validate_expression(expression: str, *, path: str) -> None:
        """调用方传入有界配置路径；编译拒绝不输出源表达式或底层异常。"""
        if len(expression) > CompilerLimits.MAX_EXPRESSION_LENGTH:
            raise InputRejectedError("EXPRESSION_TOO_LARGE", f"{path}：表达式超过大小限制")
        try:
            zen.compile_expression(expression)
        except Exception as error:
            raise InputRejectedError(
                "INVALID_EXPRESSION",
                f"{path}：ZEN 表达式无效",
                correction="按此路径读取并修正表达式，保留原业务语义及其他字段；不要用无关常量替代业务计算来绕过校验。",
            ) from error

    @staticmethod
    def _validate_rules(bundle: PolicyBundle) -> None:
        references: dict[str, set[str]] = {}
        engine = zen.ZenEngine()
        for key, rule in bundle.rules.items():
            rule_path = f"rules[{diagnostic_label(key)}]"
            references[key] = set()
            rule_nodes = rule.get("nodes")
            if not isinstance(rule_nodes, list):
                raise InputRejectedError(
                    "INVALID_RULE",
                    f"{rule_path}.nodes：缺少JDM节点数组。{JdmContract.STRUCTURE_GUIDANCE}",
                )
            if len(rule_nodes) > CompilerLimits.MAX_RULE_NODES:
                raise InputRejectedError(
                    "INVALID_RULE",
                    f"{rule_path}.nodes：纯规则节点超过 {CompilerLimits.MAX_RULE_NODES} 个的预算",
                )
            for node_index, node in enumerate(rule_nodes):
                node_path = f"{rule_path}.nodes[{node_index}]"
                if (
                    not isinstance(node, dict)
                    or not isinstance(node.get("type"), str)
                    or node.get("type") not in JdmContract.ALLOWED_NODE_TYPES
                ):
                    raise InputRejectedError(
                        "UNSAFE_RULE_NODE",
                        f"{node_path}.type：{JdmContract.NODE_TYPE_GUIDANCE}",
                        correction=JdmContract.STRUCTURE_GUIDANCE,
                    )
                if node.get("type") == "decisionNode":
                    content = node.get("content")
                    ref = content.get("key") if isinstance(content, dict) else None
                    if not isinstance(ref, str) or ref not in bundle.rules:
                        raise InputRejectedError(
                            "UNKNOWN_RULE",
                            f"{node_path}.content.key：嵌套规则必须引用同一 bundle 内的固定文件",
                        )
                    references[key].add(ref)
            try:
                engine.create_decision(canonical_json(rule)).validate()
            except Exception as error:
                raise InputRejectedError(
                    "INVALID_RULE", f"{rule_path}：ZEN 无法加载或验证规则"
                ) from error
        remaining = {key: set(value) for key, value in references.items()}
        reference_depths: dict[str, int] = {}
        while remaining:
            ready = {key for key, value in remaining.items() if not value}
            if not ready:
                raise InputRejectedError("CYCLIC_RULE", "嵌套规则存在循环引用")
            for key in sorted(ready):
                # 根和叶均计一个文件；共享引用按最长调用路径计算，不累加兄弟引用数。
                depth = 1 + max((reference_depths[ref] for ref in references[key]), default=0)
                reference_depths[key] = depth
            remaining = {key: value - ready for key, value in remaining.items() if key not in ready}
        # 完成拓扑检查后再报告深度，保留同时存在循环时的既有错误优先级。
        for key, depth in reference_depths.items():
            if depth > JdmContract.MAX_RULE_DEPTH:
                raise InputRejectedError(
                    "RULE_DEPTH_EXCEEDED",
                    f"rules[{diagnostic_label(key)}]：嵌套规则最长引用链包含根文件最多 {JdmContract.MAX_RULE_DEPTH} 个文件",
                    correction="缩短嵌套引用链，保留原业务规则与固定文件引用；不要通过删除校验或改成常量绕过执行上限。",
                )
