"""只分析候选JSON中的显式消费者；不执行规则、不猜测表达式内业务依赖。"""

from __future__ import annotations

from pydantic import JsonValue

from agent_platform.modules.changes.component_schemas import ComponentReference
from agent_platform.modules.policies.schemas import JsonObject


def _objects(value: JsonValue) -> list[JsonObject]:
    """保留当前草稿容错，只读取已经具备对象形状的列表项。"""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _mapping(value: JsonValue) -> JsonObject:
    """读取可选容器；未完成结构不被这里补写或隐式修正。"""
    return value if isinstance(value, dict) else {}


def component_references(bundle: JsonObject) -> list[ComponentReference]:
    """线性扫描图、操作、输出及嵌套JDM，返回消费者位置和实际引用。"""
    references: list[ComponentReference] = []
    graph = _mapping(bundle.get("graph"))
    for index, node in enumerate(_objects(graph.get("nodes"))):
        prefix = f"graph.nodes[id={node.get('id', index)}]"
        config = _mapping(node.get("config"))
        for field, kind in (
            ("rule_ref", "ruleset"),
            ("operation_ref", "operation"),
            ("list_ref", "list_binding"),
        ):
            target = config.get(field)
            if isinstance(target, str):
                references.append(
                    ComponentReference(path=f"{prefix}.config.{field}", kind=kind, reference=target)
                )
        llm = _mapping(config.get("llm"))
        model_ref = llm.get("model_ref")
        if isinstance(model_ref, str) and model_ref:
            references.append(ComponentReference(path=f"{prefix}.config.llm.model_ref", kind="model_binding", reference=model_ref))
        skills = llm.get("skills")
        if isinstance(skills, list):
            for skill_index, skill in enumerate(skills):
                if isinstance(skill, str):
                    references.append(ComponentReference(path=f"{prefix}.config.llm.skills[{skill_index}]", kind="skill_binding", reference=skill))
        merge = _mapping(config.get("merge"))
        branch_ref = merge.get("branch_ref")
        if isinstance(branch_ref, str):
            references.append(
                ComponentReference(
                    path=f"{prefix}.config.merge.branch_ref",
                    kind="node",
                    reference=branch_ref,
                )
            )
        for case_index, case in enumerate(_objects(merge.get("cases"))):
            for name, binding in _mapping(case.get("bindings")).items():
                if isinstance(binding, str) and binding.startswith("nodes."):
                    parts = binding.split(".")
                    if len(parts) >= 2:
                        references.append(
                            ComponentReference(
                                path=f"{prefix}.config.merge.cases[{case_index}].bindings.{name}",
                                kind="node",
                                reference=parts[1],
                            )
                        )
        for name, binding in _mapping(node.get("bindings")).items():
            if isinstance(binding, str) and binding.startswith("nodes."):
                parts = binding.split(".")
                if len(parts) >= 2:
                    references.append(
                        ComponentReference(
                            path=f"{prefix}.bindings.{name}", kind="node", reference=parts[1]
                        )
                    )
    for edge in _objects(graph.get("edges")):
        for end in ("source", "target"):
            target = edge.get(end)
            if isinstance(target, str):
                references.append(
                    ComponentReference(
                        path=f"graph.edges[{edge.get('source')}->{edge.get('target')}].{end}",
                        kind="node",
                        reference=target,
                    )
                )
    for name, operation in _mapping(bundle.get("operations")).items():
        if isinstance(operation, dict) and isinstance(
            target := operation.get("connection_ref"), str
        ):
            references.append(
                ComponentReference(
                    path=f"operations.{name}.connection_ref", kind="connection", reference=target
                )
            )
    for index, output in enumerate(_objects(bundle.get("outputs"))):
        target = output.get("connection_ref")
        if isinstance(target, str):
            references.append(
                ComponentReference(
                    path=f"outputs[{index}].connection_ref", kind="connection", reference=target
                )
            )
    for name, rule in _mapping(bundle.get("rules")).items():
        if not isinstance(rule, dict):
            continue
        for index, node in enumerate(_objects(rule.get("nodes"))):
            content = _mapping(node.get("content"))
            target = content.get("key")
            if node.get("type") == "decisionNode" and isinstance(target, str):
                references.append(
                    ComponentReference(
                        path=f"rules.{name}.nodes[id={node.get('id', index)}].content.key",
                        kind="ruleset",
                        reference=target,
                    )
                )
    return references


def unresolved_references(bundle: JsonObject) -> list[ComponentReference]:
    """定位显式悬空引用；允许调用方比较修改前后而不阻塞旧未完成草稿。"""
    graph = _mapping(bundle.get("graph"))
    nodes = {
        identifier
        for node in _objects(graph.get("nodes"))
        if isinstance(identifier := node.get("id"), str)
    }
    available: dict[str, set[str]] = {
        "node": nodes,
        "ruleset": set(_mapping(bundle.get("rules"))),
        "operation": set(_mapping(bundle.get("operations"))),
        "connection": set(_mapping(bundle.get("connections"))),
        "list_binding": set(_mapping(bundle.get("list_bindings"))),
        "model_binding": set(_mapping(bundle.get("model_bindings"))),
        "skill_binding": set(_mapping(bundle.get("skill_bindings"))),
    }
    return [ref for ref in component_references(bundle) if ref.reference not in available[ref.kind]]


def reference_identity(reference: ComponentReference) -> tuple[str, str, str]:
    """节点/边路径采用稳定业务身份，列表移位不会把未触及旧问题误认新增。"""
    return reference.kind, reference.reference, reference.path
