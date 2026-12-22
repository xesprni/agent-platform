"""策略生命周期约束；历史读取不应用此新操作守卫。"""

from enum import StrEnum

from agent_platform.modules.policies.models import Policy
from agent_platform.shared.contracts import DomainError


def require_policy_available(policy: Policy) -> None:
    """已删除入口不再接受新修改或执行；原版本、回执和快照仍可读取。"""
    if policy.deleted_at is not None:
        raise DomainError("POLICY_DELETED", "策略已删除，仅可查看历史记录", 409)


class WorkflowStatus(StrEnum):
    """流程展示状态；草稿变更不覆盖当前正式发布状态。"""

    UNPUBLISHED = "UNPUBLISHED"
    PUBLISHED = "PUBLISHED"
    PAUSED = "PAUSED"

    @classmethod
    def of(cls, policy: Policy) -> "WorkflowStatus":
        """由当前发布指针与暂停开关投影，不维护第二份可漂移状态。"""
        if policy.active_version is None:
            return cls.UNPUBLISHED
        return cls.PAUSED if policy.paused else cls.PUBLISHED


def require_policy_executable(policy: Policy) -> None:
    """只对新正式运行检查暂停；已接受运行及草稿调试继续使用原固定快照。"""
    require_policy_available(policy)
    if policy.paused:
        raise DomainError("POLICY_PAUSED", "流程已暂停，不能创建新的正式执行", 409)
