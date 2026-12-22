"""固定回放事实的数据覆盖投影，由报告与发布检查共用。

只消费服务端持久化的固定 bundle/trace，不接受客户端自报证据。未选路径必须
同时具有成功分支选择和一致的跳过记录才能排除；旧 when、错误及缺失证据保守
计入必需节点。纯投影无数据库或网络副作用，验证见 test_policy_branching。
"""

from dataclasses import dataclass
from enum import StrEnum

from agent_platform.modules.policies.schemas import JsonObject, NodeKind, QualityStatus
from agent_platform.orchestration.control_state import ControlReason


class ReplayCoverageStatus(StrEnum):
    """不适用与完整/缺失区分，不能用零分母伪造已采集数据。"""

    NOT_APPLICABLE = "NOT_APPLICABLE"
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True)
class ReplayCoverage:
    """同一证据计算的必需和实际覆盖数；门禁自行处理不适用比例。"""

    required: int
    covered: int

    @property
    def ratio(self) -> float | None:
        """没有需要消费的数据时返回 None，而非假定发生过取数。"""
        return self.covered / self.required if self.required else None

    @property
    def status(self) -> ReplayCoverageStatus:
        """状态只表达数据覆盖，不表示运行成功或业务判断正确。"""
        if not self.required:
            return ReplayCoverageStatus.NOT_APPLICABLE
        return (
            ReplayCoverageStatus.COMPLETE
            if self.required == self.covered
            else ReplayCoverageStatus.INCOMPLETE
        )

    def to_json(self) -> JsonObject:
        """保留既有报告字段名及无数据时的 null 比例。"""
        return {
            "required_data_nodes": self.required,
            "covered_data_nodes": self.covered,
            "ratio": self.ratio,
            "status": self.status.value,
        }


def replay_coverage(
    bundle: JsonObject, trace: list[JsonObject], *, include_lists: bool = True
) -> ReplayCoverage:
    """从固定运行事实计算；缺完整选择证据时不排除任何缺失节点。

    include_lists=False 仅供旧无分支候选门禁保留原来的 data 统计范围；
    公开报告和新控制流门禁同时统计名单证据，不能改写旧审核语义。
    """
    graph = bundle.get("graph")
    nodes = graph.get("nodes", []) if isinstance(graph, dict) else []
    if not isinstance(nodes, list):
        nodes = []
    data_nodes = {
        node["id"]
        for node in nodes
        if isinstance(node, dict)
        and isinstance(node.get("id"), str)
        and (
            node.get("kind") in {NodeKind.DATA, NodeKind.LLM, NodeKind.KNOWLEDGE}
            or (include_lists and node.get("kind") == NodeKind.LIST_LOOKUP)
        )
    }
    llm_nodes = {node["id"] for node in nodes if isinstance(node, dict) and node.get("kind") == NodeKind.LLM and isinstance(node.get("id"), str)}
    knowledge_nodes = {
        node["id"] for node in nodes if isinstance(node, dict)
        and node.get("kind") == NodeKind.KNOWLEDGE and isinstance(node.get("id"), str)
    }
    selections: dict[str, str] = {}
    if (
        isinstance(graph, dict)
        and type(graph.get("control_flow_version")) is int
        and graph.get("control_flow_version") == 1
    ):
        branch_ids = {
            node["id"]
            for node in nodes
            if isinstance(node, dict)
            and node.get("kind") == NodeKind.BRANCH
            and isinstance(node.get("id"), str)
        }
        for entry in trace:
            control = entry.get("control_flow")
            identifier = entry.get("node_id")
            if (
                isinstance(identifier, str)
                and identifier in branch_ids
                and entry.get("status") == QualityStatus.OK
                and isinstance(control, dict)
                and control.get("branch_id") == identifier
            ):
                selected = control.get("selected_case")
                if isinstance(selected, str):
                    selections[identifier] = selected
    excluded: set[str] = set()
    covered: set[str] = set()
    for entry in trace:
        identifier = entry.get("node_id")
        if not isinstance(identifier, str) or identifier not in data_nodes:
            continue
        if (
            entry.get("status") == QualityStatus.OK
            and (identifier not in knowledge_nodes | llm_nodes or isinstance(entry.get("evidence_key"), str))
            and (identifier not in llm_nodes or isinstance(entry.get("llm_evidence"), dict))
        ):
            covered.add(identifier)
        control = entry.get("control_flow")
        if entry.get("status") != QualityStatus.SKIPPED or not isinstance(control, dict):
            continue
        branch_id = control.get("branch_id")
        if (
            control.get("reason") == ControlReason.NOT_SELECTED
            and isinstance(branch_id, str)
            and branch_id in selections
            and control.get("selected_case") == selections[branch_id]
        ):
            excluded.add(identifier)
    required = data_nodes - excluded
    return ReplayCoverage(len(required), len(covered & required))
