"""控制派发的窄适配：已提交候选后才调用broker，观测不宣称消息持久确认。"""

import asyncio
import logging
import time
from typing import Final, Protocol

from agent_platform.bootstrap.database import Database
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

    BATCH_SIZE: Final = 100

    def __init__(
        self,
        runs: RunService,
        sender: TaskSender,
        metrics: MetricsRecorder,
        *,
        concurrency: int = 16,
        max_batches: int = 10,
    ) -> None:
        self.concurrency, self.max_batches = concurrency, max_batches
        self.runs, self.sender, self.metrics = runs, sender, metrics

    async def dispatch(self) -> int:
        """返回send调用正常返回次数，失败保留数据库重投条件；取消不伪造成功。"""
        returned = 0
        slots = asyncio.Semaphore(self.concurrency)
        for kind in self.KINDS:
            for _ in range(self.max_batches):
                batch = await self.runs.dispatchable(kind=kind)
                returned += sum(
                    await asyncio.gather(*(self._send(kind, run_id, slots) for run_id in batch))
                )
                if len(batch) < self.BATCH_SIZE:
                    break
        return returned

    async def _send(self, kind: RunKind, run_id: str, slots: asyncio.Semaphore) -> int:
        async with slots:
            started = time.monotonic()
            outcome = Outcome.SUCCESS
            try:
                await self.sender.send(kind, run_id)
                return 1
            except asyncio.CancelledError:
                outcome = Outcome.CANCELLED
                raise
            except Exception:
                outcome = Outcome.ERROR
                logger.warning("broker调用失败，等待持久补投", extra={"kind": kind.value})
                return 0
            finally:
                labels = RunLabels(run_kind=kind, outcome=outcome)
                self.metrics.observe(Observation(name=MetricName.BROKER_SEND_CALLS, labels=labels))
                self.metrics.observe(
                    Observation(
                        name=MetricName.BROKER_SEND_SECONDS,
                        labels=labels,
                        value=time.monotonic() - started,
                    )
                )


class ImmediateDispatch:
    """宿主事件循环内的有界快速投递。满载或失败交还持久补偿，不重试网络调用。"""

    def __init__(self, sender: TaskSender, concurrency: int) -> None:
        self.sender, self.limit = sender, concurrency
        self.pending: set[asyncio.Task[None]] = set()

    def submit(self, kind: str, run_id: str) -> None:
        """仅在提交退出后调用。保持 PENDING 至领取，控制扫描的重复唤醒由行锁去重。"""
        if kind not in ControlDispatcher.KINDS:
            return
        if len(self.pending) >= self.limit:
            logger.warning("即时派发已满，等待持久补投")
            return
        task = asyncio.create_task(self._send(RunKind(kind), run_id))
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

    async def _send(self, kind: RunKind, run_id: str) -> None:
        try:
            await self.sender.send(kind, run_id)
        except Exception:
            logger.warning("即时派发失败，等待持久补投", extra={"kind": kind.value})

    async def close(self) -> None:
        """退出时取消等待，已发出的消息可能照常到达。"""
        for task in self.pending:
            task.cancel()
        await asyncio.gather(*self.pending, return_exceptions=True)


def attach_dispatch(database: Database) -> ImmediateDispatch:
    """仅实际运行的宿主加载 Celery 传输配置，复用发送预算和路由。"""
    from agent_platform.entrypoints.worker.celery_app import CeleryTaskSender, options

    dispatch = ImmediateDispatch(CeleryTaskSender(), options.dispatch_concurrency)
    database.run_wakeup = dispatch.submit
    return dispatch
