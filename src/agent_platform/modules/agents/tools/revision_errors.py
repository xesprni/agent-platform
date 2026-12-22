"""候选工具的可修正参数冲突；真实并发编辑和运行fence仍由原服务拒绝。"""

from typing import Final

from agent_platform.shared.contracts import DomainError


class CandidateRevisionArgumentMismatch(DomainError):
    """当前候选仍与本轮成功回执一致，但模型沿用了推进前的旧修订。

    仅由完成权限、候选归属及行锁检查的网关构造；本次写入尚未发生。
    公开错误码保留兼容，运行时根据专属类型反馈，不能全局放行版本冲突。
    """

    CODE: Final = "REVISION_CONFLICT"

    def __init__(self, current_revision: int) -> None:
        """current_revision为服务端核实的本轮成功回执修订，不接受模型指定。"""
        super().__init__(
            self.CODE,
            f"本轮前面的工具已将候选更新至修订{current_revision}，本次调用仍使用旧修订，本次修改未执行",
            409,
        )
