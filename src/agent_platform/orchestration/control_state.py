"""一次运行的条件选择与门控状态，不访问数据库、连接器或全局缓存。

PolicyControlState 由 Runner 按已编译计划创建；选择只在同一事件循环内写入。
控制节点事件完成后再读取，未选路径在绑定和取数之前关闭。错误与未选择分别
由 Runner 记录，不把失败选择当作默认路径。验证见 test_policy_branching。
"""

from __future__ import annotations

from enum import StrEnum

from agent_platform.modules.policies.control_flow import (
    BranchGate,
    ControlFlowError,
    ControlFlowPlan,
)
from agent_platform.modules.policies.schemas import PolicyNode
from agent_platform.shared.contracts import DomainError


class ControlReason(StrEnum):
    """轨迹中的控制原因，业务错误仍保留原错误码。"""

    NOT_SELECTED = "BRANCH_NOT_SELECTED"
    UNAVAILABLE = "BRANCH_UNAVAILABLE"


class PolicyControlState:
    """仅保存本次求值的出口，静态区域来自不可变计划。"""

    def __init__(self, plan: ControlFlowPlan) -> None:
        self._gates = dict(plan.gates)
        self._selections: dict[str, str] = {}

    def gates(self, node_id: str) -> tuple[BranchGate, ...]:
        """返回从外到内门控；老图为空，不改变旧 when。"""
        return self._gates.get(node_id, ())

    def select(self, branch_id: str, case_id: str) -> None:
        """条件已严格布尔求值后固定出口，禁止同一次运行中重新选择。"""
        if branch_id in self._selections:
            raise DomainError(
                ControlFlowError.BRANCH_ALREADY_SELECTED, "同一次运行不能重复选择分支"
            )
        self._selections[branch_id] = case_id

    def selected(self, branch_id: str) -> str | None:
        """未成功选择时返回 None，调用者不能解释为默认出口。"""
        return self._selections.get(branch_id)

    def inactive(self, node_id: str) -> bool:
        """只识别已确认未选中的依赖，未知选择必须继续等待。"""
        return any(
            self.selected(gate.branch_id) is not None
            and self.selected(gate.branch_id) != gate.case_id
            for gate in self.gates(node_id)
        )

    def bindings(self, node: PolicyNode) -> dict[str, str]:
        """汇合只返回所选字段映射，未选映射不进入绑定或动态输入校验。"""
        merge = node.config.merge
        if merge is None:
            return node.bindings
        selected = self.selected(merge.branch_ref)
        for case in merge.cases:
            if case.case_id == selected:
                return case.bindings
        raise DomainError(ControlFlowError.BRANCH_UNAVAILABLE, "配对条件分支没有有效选择")
