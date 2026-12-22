"""在本容器 Celery 主消费者的真实事件循环中报告心跳。"""

from __future__ import annotations

from typing import Final

from celery import Celery, bootsteps, signals
from celery.worker import state as worker_state
from celery.worker.consumer import Consumer
from celery.worker.consumer.tasks import Tasks
from kombu.asynchronous.timer import Entry

from agent_platform.entrypoints.runtime_health import Role, RolePhase, RuntimeHealth, WorkerLoad


class ConsumerHeartbeat(bootsteps.StartStopStep):
    """连接恢复时 Celery 重新启动此步骤；只有消费循环执行了回调才报告就绪。"""

    requires = (Tasks,)
    PERIOD_SECONDS: Final = 2.0

    def __init__(self, parent: Consumer, **options: object) -> None:
        super().__init__(parent, **options)
        self.health = RuntimeHealth.from_environment()
        self.enabled = self.health.enabled
        self.epoch = 0
        self.timer_entry: Entry | None = None

    def start(self, parent: Consumer) -> None:
        """订阅建立之前排入事件循环；消费循环首次运行才有机会执行回调。"""
        self.epoch += 1
        parent.call_soon(self._observe, parent, self.epoch)

    def _observe(self, parent: Consumer, epoch: int) -> None:
        if self.epoch != epoch:
            return
        # 主消费者已跟踪接受和结束执行的回执，只读取本机计数，不广播 inspect。
        slots = parent.pool.num_processes
        load = WorkerLoad(
            active_tasks=len(worker_state.active_requests),
            pool_slots=slots if isinstance(slots, int) and slots >= 0 else None,
        )
        self.health.report(Role.WORKER, RolePhase.ACTIVE, worker=load)
        # 仅保留一个下次回调。即使阻塞式 transport 使用独立 timer 线程，也必须
        # 转回实际处理投递的消费循环执行，防止 timer 活着而消费已停时探针误报。
        self.timer_entry = parent.timer.call_after(
            self.PERIOD_SECONDS, parent.call_soon, (self._observe, parent, epoch)
        )

    def stop(self, parent: Consumer) -> None:
        """连接中断与正常关闭都会停止 bootstep，允许存活探针在退避期间通过。"""
        self.epoch += 1
        if self.timer_entry is not None:
            self.timer_entry.cancel()
            self.timer_entry = None
        self.health.report(Role.WORKER, RolePhase.UNAVAILABLE)

    shutdown = stop


def _worker_starting(**_: object) -> None:
    RuntimeHealth.from_environment().report(Role.WORKER, RolePhase.STARTING)


def _worker_stopped(**_: object) -> None:
    RuntimeHealth.from_environment().report(Role.WORKER, RolePhase.STOPPED)


def register_consumer_health(app: Celery) -> None:
    """独立 Worker 保持原有 bootstep；组合 Worker 注册连接前、消费中和退出状态。"""
    if RuntimeHealth.from_environment().enabled:
        app.steps["consumer"].add(ConsumerHeartbeat)
        signals.worker_init.connect(_worker_starting, weak=False)
        signals.worker_shutdown.connect(_worker_stopped, weak=False)
