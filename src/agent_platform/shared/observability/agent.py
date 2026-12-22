"""Agent 工具和 SDK 持久化的有界调用观测，不持有业务状态或 I/O 客户端。"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Final

from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import (
    CheckpointLabels,
    CheckpointOperation,
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    ToolFamily,
    ToolLabels,
)
from agent_platform.shared.observability.registry import NullMetrics


def call_outcome(error: BaseException) -> Outcome:
    """只依据异常类型与受控状态分类；原异常继续传播，不读取其正文。"""
    if isinstance(error, (asyncio.CancelledError, GeneratorExit)):
        return Outcome.CANCELLED
    if isinstance(error, TimeoutError):
        return Outcome.TIMEOUT
    if isinstance(error, DomainError) and 400 <= error.status_code < 500:
        return Outcome.REJECTED
    return Outcome.ERROR


@dataclass(kw_only=True)
class CallResult:
    """返回错误对象而未抛异常时，由 SDK 边界显式标记失败。"""

    outcome: Outcome = Outcome.SUCCESS

    def mark_error(self) -> None:
        """只改变本次观测，不改变工具返回值或平台事务。"""
        self.outcome = Outcome.ERROR


class ToolCallMetrics:
    """包住完整工具入口，包含授权、预算、并发等待和 handler，不是纯远端耗时。"""

    # 这是观测投影，不参与授权；新增 SDK 文件工具在同步目录前落入 OTHER。
    FILE_TOOLS: Final = frozenset({"ls", "read_file", "write_file", "edit_file", "glob", "grep"})

    def __init__(self, metrics: MetricsRecorder | None = None) -> None:
        self.metrics = metrics if metrics is not None else NullMetrics()

    @classmethod
    def family(cls, name: str) -> ToolFamily:
        """任意名称只映射有限类别，不保存或导出名称；不能据此认定工具已授权。"""
        if name in cls.FILE_TOOLS:
            return ToolFamily.FILES
        if name.startswith(("rules_", "rules.")):
            return ToolFamily.RULES
        if name.startswith(("doris_", "doris.")):
            return ToolFamily.DORIS
        if name.startswith("mcp_"):
            return ToolFamily.MCP
        return ToolFamily.OTHER

    @contextmanager
    def call(self, name: str) -> Iterator[CallResult]:
        """每次实际进入计一次；取消/异常原样抛出，ToolMessage error 由调用方标记。"""
        family = self.family(name)
        started = monotonic()
        result = CallResult()
        try:
            yield result
        except BaseException as error:
            result.outcome = call_outcome(error)
            raise
        finally:
            labels = ToolLabels(family=family, outcome=result.outcome)
            self.metrics.observe(Observation(name=MetricName.TOOL_CALLS, labels=labels))
            self.metrics.observe(
                Observation(
                    name=MetricName.TOOL_SECONDS, labels=labels, value=monotonic() - started
                )
            )


class CheckpointCallMetrics:
    """单次 SDK 操作收据；列表按每次推进累加，排除消费者处理条目的时间。"""

    def __init__(self, metrics: MetricsRecorder, operation: CheckpointOperation) -> None:
        self.metrics = metrics
        self.operation = operation
        self.seconds = 0.0
        self.outcome = Outcome.SUCCESS

    @contextmanager
    def active(self) -> Iterator[None]:
        """只包住 SDK 的一次 await/关闭过程，允许列表多次使用。"""
        started = monotonic()
        try:
            yield
        finally:
            self.seconds += monotonic() - started

    def emit(self) -> None:
        """由拥有整个调用的适配器在 finally 中恰好调用一次。"""
        labels = CheckpointLabels(operation=self.operation, outcome=self.outcome)
        self.metrics.observe(Observation(name=MetricName.CHECKPOINT_CALLS, labels=labels))
        self.metrics.observe(
            Observation(name=MetricName.CHECKPOINT_SECONDS, labels=labels, value=self.seconds)
        )
