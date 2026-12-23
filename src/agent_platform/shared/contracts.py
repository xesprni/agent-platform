"""执行器与应用服务之间的稳定、与 ORM 无关的契约。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


class DomainError(Exception):
    """可返回调用方的业务错误，不包含凭据或内部异常正文。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class ToolFeedbackError(DomainError):
    """具有明确结果的安全业务反馈；不自动重试，也不推断未执行或已回滚。

    来源必须保证没有未知业务副作用，例如只读查询被源端明确拒绝、受管连接
    探测确认失败。未知提交、授权变化、审计/回执失败绝不能构造本类型。
    InputRejectedError进一步限定尚未提交或原子回滚的输入拒绝。
    """

    def __init__(self, code: str, message: str, status_code: int = 400, *,
                 correction: str = "根据明确失败结果修正下一步或向用户说明限制；不要自动重放已成功或结果未知的操作") -> None:
        super().__init__(code, message, status_code)
        self.correction = correction


class InputRejectedError(ToolFeedbackError):
    """可纠正输入或静态配置的明确拒绝，公开码和HTTP语义保持不变。

    仅在本次操作尚未提交、没有外部副作用，或调用方短事务能够完整回滚时
    构造。禁止用来包装任意DomainError、权限/fence、未知执行、提交/回滚或
    审计失败；异常必须先穿过事务退出，再由Agent适配层转换为模型反馈。
    correction为安全的修正指引，不含凭据或未授权资源；不会触发自动重试。
    """

    def __init__(self, code: str, message: str, status_code: int = 400, *,
                 correction: str = "检查参数或读取当前授权对象，修正后使用新的工具调用；不要重做已成功操作") -> None:
        super().__init__(code, message, status_code)
        self.correction = correction


@dataclass(frozen=True, kw_only=True)
class ExecutionContext:
    """可信执行身份与预算；deadline为空表示无总时限，租约和取消仍独立生效。"""

    tenant_id: str
    actor_id: str
    run_id: str
    deadline: datetime | None
    as_of_time: datetime
    attempt_token: str
    workload: str = "rule.online"
    permissions: frozenset[str] = field(default_factory=frozenset)


class SnapshotStore(Protocol):
    """固定实际消费的数据；实现必须拒绝过期 attempt 写入。"""

    async def get(self, key: str) -> dict[str, Any] | None:
        """读取本 run 已持久化的采集证据。"""
        ...

    async def put(self, key: str, value: dict[str, Any]) -> dict[str, Any] | None:
        """仅在有效 attempt 下写入未固定的快照，已有值不可覆盖。返回已提交字典，旧适配器返回空时需回读。"""
        ...


@runtime_checkable
class SnapshotBatchReader(Protocol):
    """有界证据集合读取端口；模型回放一次校验全部支撑步骤，避免逐条查询。"""

    async def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        """缺失键不返回；实现保留既有运行授权、租户及固定复制约束。"""
        ...
