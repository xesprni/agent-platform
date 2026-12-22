"""候选原始JSON的局部编辑对象；保持未完成草稿，不建立第二套状态模型。"""

from __future__ import annotations

from copy import deepcopy
from enum import StrEnum
from typing import Final

from pydantic import JsonValue

from agent_platform.modules.changes.component_references import (
    reference_identity,
    unresolved_references,
)
from agent_platform.modules.changes.component_schemas import ComponentReference
from agent_platform.modules.policies.schemas import JsonObject, PolicyEdge, PolicyNode
from agent_platform.shared.contracts import InputRejectedError


class CandidateComponentError(StrEnum):
    """组件编辑领域错误，避免不同入口手写不一致错误码。"""

    NOT_FOUND = "CANDIDATE_COMPONENT_NOT_FOUND"
    INVALID = "CANDIDATE_COMPONENT_INVALID"
    IN_USE = "CANDIDATE_COMPONENT_IN_USE"
    REFERENCE_INVALID = "CANDIDATE_REFERENCE_INVALID"


class CandidateDocument:
    """编辑独立原始JSON副本，最终事务和状态转换始终由RuleService负责。"""

    MAX_REFERENCE_HINTS: Final = 10

    def __init__(self, bundle: JsonObject) -> None:
        self.original = deepcopy(bundle)
        self.bundle = deepcopy(bundle)

    def mapping(self, name: str) -> JsonObject:
        """取得可修改对象；只为缺失字段建容器，不覆盖已有错误形状。"""
        if name not in self.bundle:
            self.bundle[name] = {}
        value = self.bundle[name]
        if not isinstance(value, dict):
            raise InputRejectedError(CandidateComponentError.INVALID, f"候选字段 {name} 必须为对象")
        return value

    def graph_items(self, name: str) -> list[JsonValue]:
        """取得图节点/边容器；空列表可暂存，完整图约束留给发布检查。"""
        graph = self.mapping("graph")
        if name not in graph:
            graph[name] = []
        items = graph[name]
        if not isinstance(items, list):
            raise InputRejectedError(
                CandidateComponentError.INVALID, f"候选字段 graph.{name} 必须为列表"
            )
        return items

    def upsert_node(self, node: PolicyNode) -> None:
        """只替换明确节点；重复id的旧错误要求先修正，不猜测覆盖哪项。"""
        items = self.graph_items("nodes")
        positions = [
            index
            for index, item in enumerate(items)
            if isinstance(item, dict) and item.get("id") == node.id
        ]
        if len(positions) > 1:
            raise InputRejectedError("DUPLICATE_NODE", "候选存在重复节点ID，请先显式修复")
        value = node.model_dump(mode="json")
        if positions:
            items[positions[0]] = value
        else:
            items.append(value)

    def remove_node(self, node_id: str) -> None:
        """只移除节点本身，不悄悄删除消费者或控制边。"""
        items = self.graph_items("nodes")
        if not any(isinstance(item, dict) and item.get("id") == node_id for item in items):
            raise InputRejectedError(CandidateComponentError.NOT_FOUND, "候选节点不存在", 404)
        items[:] = [
            item for item in items if not isinstance(item, dict) or item.get("id") != node_id
        ]

    def add_edge(self, edge: PolicyEdge) -> None:
        """相同显式边幂等，不清理其他草稿内容。"""
        items = self.graph_items("edges")
        if not any(self._matches_edge(item, edge) for item in items):
            items.append(edge.model_dump(mode="json"))

    def remove_edge(self, edge: PolicyEdge) -> None:
        """按确切起终点移除边，缺失时报告不存在。"""
        items = self.graph_items("edges")
        if not any(self._matches_edge(item, edge) for item in items):
            raise InputRejectedError(CandidateComponentError.NOT_FOUND, "候选控制边不存在", 404)
        items[:] = [item for item in items if not self._matches_edge(item, edge)]

    @staticmethod
    def _matches_edge(value: JsonValue, edge: PolicyEdge) -> bool:
        return (
            isinstance(value, dict)
            and value.get("source") == edge.source
            and value.get("target") == edge.target
            and value.get("source_case") == edge.source_case
        )

    def remove(self, container: str, reference: str) -> None:
        """移除单项；调用方在全部动作后统一检查消费者，支持相关图原子修改。"""
        values = self.mapping(container)
        if reference not in values:
            raise InputRejectedError(
                CandidateComponentError.NOT_FOUND, f"候选组件 {reference} 不存在", 404
            )
        del values[reference]

    def require_no_new_dangling(self) -> None:
        """只拒绝本次新增悬空引用，允许未触及的旧不完整结构继续编辑。"""
        prior = {reference_identity(item) for item in unresolved_references(self.original)}
        added = [
            item
            for item in unresolved_references(self.bundle)
            if reference_identity(item) not in prior
        ]
        if added:
            self.reject_references(added, code=CandidateComponentError.REFERENCE_INVALID)

    @classmethod
    def reject_references(
        cls,
        references: list[ComponentReference],
        *,
        code: CandidateComponentError = CandidateComponentError.IN_USE,
    ) -> None:
        """有界错误提示保留消费者位置；完整引用可用组件get读取。"""
        locations = "、".join(item.path for item in references[: cls.MAX_REFERENCE_HINTS])
        raise InputRejectedError(
            code, f"组件仍有引用或新增无效引用（共{len(references)}处）：{locations}", 409
        )
