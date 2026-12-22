"""控制派发的窄适配：已提交候选后才调用broker，观测不宣称消息持久确认。"""

import asyncio
import logging
import time
from typing import Final, Protocol

from agent_platform.modules.runs.service import RunService
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    RunKind,
    RunLabels,
)

logger = logging.getLogger(__name__)


class TaskSender(Protocol):
    """只负责一次有界配置的传输调用；返回不等于消费者确认或broker持久化。"""

    async def send(self, kind: RunKind, run_id: str) -> None: ...


class ControlDispatcher:
    """按原MySQL补投窗口调用发送器，无数据库事务跨越网络I/O。"""

    KINDS: Final = (RunKind.RULE, RunKind.AGENT, RunKind.SCHEDULE, RunKind.REPLAY)

    def __init__(self, runs: RunService, sender: TaskSender, metrics: MetricsRecorder) -> None:
        self.runs, self.sender, self.metrics = runs, sender, metrics

    async def dispatch(self) -> int:
        """返回send调用正常返回次数，失败保留数据库重投条件；取消不伪造成功。"""
        returned = 0
        for kind in self.KINDS:
            for run_id in await self.runs.dispatchable(kind=kind):
                started = time.monotonic()
                outcome = Outcome.SUCCESS
                try:
                    await self.sender.send(kind, run_id)
                    returned += 1
                except asyncio.CancelledError:
                    outcome = Outcome.CANCELLED
                    raise
                except Exception:
                    outcome = Outcome.ERROR
                    logger.warning("broker调用失败，等待持久补投", extra={"kind": kind.value})
                finally:
                    labels = RunLabels(run_kind=kind, outcome=outcome)
                    self.metrics.observe(
                        Observation(name=MetricName.BROKER_SEND_CALLS, labels=labels)
                    )
                    self.metrics.observe(
                        Observation(
                            name=MetricName.BROKER_SEND_SECONDS,
                            labels=labels,
                            value=time.monotonic() - started,
                        )
                    )
        return returned
