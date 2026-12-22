"""结构化首次命中区域的编译计划。

入口为 ControlFlowCompiler.compile，依赖完整静态 DAG 与 Schema，禁止外部 I/O。
区域通过分支出口展开、在配对汇合停止；最多 256 节点的图按区域线性扫描，
不枚举条件组合。运行器消费不可变计划，错误以定位到节点的受控拒绝表达。
验证入口为 test_policy_branching；用户配置示例见内置 zen-jdm 分支指南。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from agent_platform.modules.policies.schemas import NodeKind, PolicyBundle, PolicyNode
from agent_platform.shared.contracts import InputRejectedError


class ControlFlowError(StrEnum):
    """编译与执行控制错误的封闭协议码，供诊断和工具共用。"""

    CONTROL_FLOW_VERSION_REQUIRED = "CONTROL_FLOW_VERSION_REQUIRED"
    BRANCH_CONFIG_INVALID = "BRANCH_CONFIG_INVALID"
    MERGE_CONFIG_INVALID = "MERGE_CONFIG_INVALID"
    CONTROL_CONFIG_CONFLICT = "CONTROL_CONFIG_CONFLICT"
    MERGE_BINDINGS_INVALID = "MERGE_BINDINGS_INVALID"
    DUPLICATE_BRANCH_CASE = "DUPLICATE_BRANCH_CASE"
    BRANCH_EDGE_INVALID = "BRANCH_EDGE_INVALID"
    UNKNOWN_BRANCH = "UNKNOWN_BRANCH"
    DUPLICATE_MERGE = "DUPLICATE_MERGE"
    MISSING_MERGE = "MISSING_MERGE"
    MERGE_CASES_INVALID = "MERGE_CASES_INVALID"
    MERGE_FIELDS_MISMATCH = "MERGE_FIELDS_MISMATCH"
    BRANCH_OUTLETS_INVALID = "BRANCH_OUTLETS_INVALID"
    BRANCH_PATH_ESCAPE = "BRANCH_PATH_ESCAPE"
    BRANCH_PATH_UNCLOSED = "BRANCH_PATH_UNCLOSED"
    BRANCH_PATH_OVERLAP = "BRANCH_PATH_OVERLAP"
    BRANCH_NESTING_INVALID = "BRANCH_NESTING_INVALID"
    BRANCH_CROSS_REFERENCE = "BRANCH_CROSS_REFERENCE"
    BRANCH_ENTRY_INVALID = "BRANCH_ENTRY_INVALID"
    BRANCH_ALREADY_SELECTED = "BRANCH_ALREADY_SELECTED"
    BRANCH_UNAVAILABLE = "BRANCH_UNAVAILABLE"


@dataclass(frozen=True)
class BranchGate:
    """节点必须满足的一个分支选择，按从外到内排列。"""

    branch_id: str
    case_id: str


@dataclass(frozen=True)
class BranchRegion:
    """一个分支和唯一汇合及各互斥路径所属节点。"""

    branch_id: str
    merge_id: str
    cases: tuple[tuple[str, frozenset[str]], ...]


@dataclass(frozen=True)
class ControlFlowPlan:
    """只保存结构，不含一次运行的选择或可变缓存。"""

    regions: tuple[BranchRegion, ...] = ()
    gates: tuple[tuple[str, tuple[BranchGate, ...]], ...] = ()


class ControlFlowCompiler:
    """验证单出口配对区域及跨路径引用；不替代原图环检测与资源校验。"""

    @staticmethod
    def validate_config(bundle: PolicyBundle) -> None:
        """在引用收集前拒绝错配配置，确保后续分析读取可信类型。"""
        control_nodes = {NodeKind.BRANCH, NodeKind.MERGE}
        if any(node.kind in control_nodes for node in bundle.graph.nodes):
            if bundle.graph.control_flow_version != 1:
                raise InputRejectedError(
                    ControlFlowError.CONTROL_FLOW_VERSION_REQUIRED,
                    "分支图必须声明 control_flow_version=1",
                )
        for node in bundle.graph.nodes:
            if (node.kind == NodeKind.BRANCH) != (node.config.branch is not None):
                ControlFlowCompiler._reject(
                    ControlFlowError.BRANCH_CONFIG_INVALID, node.id, "仅条件分支必须配置 branch"
                )
            if (node.kind == NodeKind.MERGE) != (node.config.merge is not None):
                ControlFlowCompiler._reject(
                    ControlFlowError.MERGE_CONFIG_INVALID, node.id, "仅分支汇合必须配置 merge"
                )
            if node.kind in control_nodes and (
                node.config.when is not None
                or node.config.operation_ref is not None
                or node.config.rule_ref is not None
                or node.config.list_ref is not None
                or node.config.expressions
                or node.config.features
            ):
                ControlFlowCompiler._reject(
                    ControlFlowError.CONTROL_CONFIG_CONFLICT,
                    node.id,
                    "控制节点不能叠加 when 或其他节点专有配置",
                )
            if node.kind == NodeKind.MERGE and node.bindings:
                ControlFlowCompiler._reject(
                    ControlFlowError.MERGE_BINDINGS_INVALID,
                    node.id,
                    "汇合输入必须按 cases 分别映射",
                )
            branch = node.config.branch
            if branch is not None:
                identifiers = [case.id for case in branch.cases] + [branch.default_case.id]
                if len(set(identifiers)) != len(identifiers):
                    ControlFlowCompiler._reject(
                        ControlFlowError.DUPLICATE_BRANCH_CASE,
                        node.id,
                        "条件与默认出口 ID 必须唯一",
                    )
        for edge in bundle.graph.edges:
            source = next((node for node in bundle.graph.nodes if node.id == edge.source), None)
            if source is not None and (
                (source.kind == NodeKind.BRANCH) != (edge.source_case is not None)
            ):
                ControlFlowCompiler._reject(
                    ControlFlowError.BRANCH_EDGE_INVALID,
                    edge.source,
                    "分支边必须标出口，普通边不能标出口",
                )

    def compile(
        self, bundle: PolicyBundle, dependencies: dict[str, set[str]], levels: list[tuple[str, ...]]
    ) -> ControlFlowPlan:
        """生成区域和门控；dependencies 为含所有候选映射的已确认无环依赖全集。"""
        nodes = {node.id: node for node in bundle.graph.nodes}
        outgoing: dict[str, set[str]] = {identifier: set() for identifier in nodes}
        ancestors: dict[str, set[str]] = {}
        order: dict[str, int] = {}
        for level in levels:
            for identifier in level:
                order[identifier] = len(order)
                ancestors[identifier] = set(dependencies[identifier])
                for source in dependencies[identifier]:
                    outgoing[source].add(identifier)
                    ancestors[identifier].update(ancestors[source])
        branches = [node for node in nodes.values() if node.kind == NodeKind.BRANCH]
        merges: dict[str, PolicyNode] = {}
        for node in nodes.values():
            merge = node.config.merge
            if merge is None:
                continue
            if merge.branch_ref not in nodes or nodes[merge.branch_ref].kind != NodeKind.BRANCH:
                self._reject(
                    ControlFlowError.UNKNOWN_BRANCH, node.id, "merge.branch_ref 必须引用条件分支"
                )
            if merge.branch_ref in merges:
                self._reject(
                    ControlFlowError.DUPLICATE_MERGE, node.id, "一个条件分支只能对应一个汇合"
                )
            merges[merge.branch_ref] = node
        regions: list[BranchRegion] = []
        for branch_node in branches:
            branch = branch_node.config.branch
            if branch is None:
                continue  # validate_config 已保证；保留窄类型分支。
            merge_node = merges.get(branch_node.id)
            if merge_node is None or merge_node.config.merge is None:
                self._reject(ControlFlowError.MISSING_MERGE, branch_node.id, "缺少配对分支汇合")
                continue
            case_ids = [case.id for case in branch.cases] + [branch.default_case.id]
            mapped_ids = [case.case_id for case in merge_node.config.merge.cases]
            if len(set(mapped_ids)) != len(mapped_ids) or set(mapped_ids) != set(case_ids):
                self._reject(
                    ControlFlowError.MERGE_CASES_INVALID,
                    merge_node.id,
                    "cases 必须完整且唯一覆盖分支出口",
                )
            field_sets = [set(case.bindings) for case in merge_node.config.merge.cases]
            if any(fields != field_sets[0] for fields in field_sets):
                self._reject(
                    ControlFlowError.MERGE_FIELDS_MISMATCH,
                    merge_node.id,
                    "每条路径必须映射相同输出字段",
                )
            edges = [edge for edge in bundle.graph.edges if edge.source == branch_node.id]
            if len(edges) != len(case_ids) or {edge.source_case for edge in edges} != set(case_ids):
                self._reject(
                    ControlFlowError.BRANCH_OUTLETS_INVALID,
                    branch_node.id,
                    "每个条件及默认出口必须且只能连接一个入口",
                )
            occupied: set[str] = set()
            cases: list[tuple[str, frozenset[str]]] = []
            for edge in edges:
                members: set[str] = set()
                pending = [edge.target]
                reached_merge = False
                while pending:
                    identifier = pending.pop()
                    if identifier == merge_node.id:
                        reached_merge = True
                        continue
                    if identifier in members:
                        continue
                    members.add(identifier)
                    if nodes[identifier].kind == NodeKind.OUTPUT or not outgoing[identifier]:
                        self._reject(
                            ControlFlowError.BRANCH_PATH_ESCAPE,
                            identifier,
                            "分支路径必须先到配对汇合再输出",
                        )
                    pending.extend(outgoing[identifier])
                if not reached_merge:
                    self._reject(
                        ControlFlowError.BRANCH_PATH_UNCLOSED,
                        branch_node.id,
                        "出口路径未到达配对汇合",
                    )
                if occupied & members:
                    self._reject(
                        ControlFlowError.BRANCH_PATH_OVERLAP,
                        branch_node.id,
                        "互斥路径只能在配对汇合相交",
                    )
                occupied.update(members)
                if edge.source_case is not None:
                    cases.append((edge.source_case, frozenset(members)))
            regions.append(BranchRegion(branch_node.id, merge_node.id, tuple(cases)))
        regions.sort(key=lambda region: order[region.branch_id])
        gates = {
            identifier: tuple(
                BranchGate(region.branch_id, case_id)
                for region in regions
                for case_id, members in region.cases
                if identifier in members
            )
            for identifier in nodes
        }
        for region in regions:
            if gates[region.branch_id] != gates[region.merge_id]:
                self._reject(
                    ControlFlowError.BRANCH_NESTING_INVALID,
                    region.branch_id,
                    "分支与汇合必须位于同一外层路径",
                )
        for node in nodes.values():
            merge = node.config.merge
            if merge is not None:
                for case in merge.cases:
                    allowed_gates = (*gates[node.id], BranchGate(merge.branch_ref, case.case_id))
                    self._validate_sources(node.id, case.bindings, allowed_gates, gates, ancestors)
                # 显式汇合边仅允许配对区域或其分支之前的公共祖先。
                for source in dependencies[node.id]:
                    source_gates = gates[source]
                    if source_gates and any(gate not in gates[node.id] for gate in source_gates):
                        if not any(gate.branch_id == merge.branch_ref for gate in source_gates):
                            self._reject(
                                ControlFlowError.BRANCH_CROSS_REFERENCE,
                                node.id,
                                "汇合不能等待另一个未闭合区域",
                            )
            else:
                if node.config.inherit_input_from is None:
                    self._validate_sources(node.id, node.bindings, gates[node.id], gates, ancestors)
                for source in dependencies[node.id]:
                    self._validate_source(node.id, source, gates[node.id], gates, ancestors)
        return ControlFlowPlan(tuple(regions), tuple(gates.items()))

    @classmethod
    def _validate_sources(
        cls,
        identifier: str,
        bindings: dict[str, str],
        target_gates: tuple[BranchGate, ...],
        gates: dict[str, tuple[BranchGate, ...]],
        ancestors: dict[str, set[str]],
    ) -> None:
        for binding in bindings.values():
            if binding.startswith("nodes."):
                cls._validate_source(
                    identifier, binding.split(".")[1], target_gates, gates, ancestors
                )

    @classmethod
    def _validate_source(
        cls,
        identifier: str,
        source: str,
        target_gates: tuple[BranchGate, ...],
        gates: dict[str, tuple[BranchGate, ...]],
        ancestors: dict[str, set[str]],
    ) -> None:
        if any(gate not in target_gates for gate in gates[source]):
            cls._reject(
                ControlFlowError.BRANCH_CROSS_REFERENCE,
                identifier,
                "不能读取另一互斥路径或未汇合区域的数据",
            )
        for gate in target_gates:
            if (
                gate not in gates[source]
                and source != gate.branch_id
                and source not in ancestors[gate.branch_id]
            ):
                cls._reject(
                    ControlFlowError.BRANCH_ENTRY_INVALID,
                    identifier,
                    "外部依赖必须在分支之前已就绪；将取数放入所属路径",
                )

    @staticmethod
    def _reject(code: ControlFlowError, node_id: str, message: str) -> None:
        raise InputRejectedError(code, f"graph.nodes[{node_id}]: {message}")
