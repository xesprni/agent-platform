"""运行事务的有限观测收据；构造不产生副作用，拥有者成功提交后才交给进程指标。"""

from dataclasses import dataclass
from datetime import datetime

from agent_platform.bootstrap.database import aware
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    RunKind,
    RunLabels,
)


@dataclass(frozen=True, kw_only=True)
class RunMetricReceipt:
    """只带低基数不可变标量，无ORM、标识、输入或事务引用；每次提交由拥有者发出一次。"""

    observations: tuple[Observation, ...] = ()

    def emit(self, recorder: MetricsRecorder) -> None:
        """仅在外层事务成功提交后调用；事务失败时丢弃，禁止用于持久业务计费。"""
        for observation in self.observations:
            recorder.observe(observation)


class RunMetricBuilder:
    """从已锁定事实提取有限观测；不查库、不回填旧历史，不用当前时刻猜缺失时间。"""

    @staticmethod
    def claimed(row: Run, now: datetime) -> RunMetricReceipt:
        """首次排队从接受到领取；ready等待排除退避，租约恢复没有ready时间故不记录。"""
        if row.kind not in RunKind:
            return RunMetricReceipt()
        labels = RunLabels(run_kind=RunKind(row.kind), outcome=Outcome.UNKNOWN)
        observations = []
        if row.attempt == 0:
            duration = (aware(now) - aware(row.created_at)).total_seconds()
            if duration >= 0:
                observations.append(
                    Observation(
                        name=MetricName.RUN_FIRST_QUEUE_SECONDS, labels=labels, value=duration
                    )
                )
        if row.status in {RunStatus.QUEUED, RunStatus.RETRY_WAIT}:
            duration = (aware(now) - aware(row.next_attempt_at)).total_seconds()
            if duration >= 0:
                observations.append(
                    Observation(
                        name=MetricName.RUN_READY_WAIT_SECONDS, labels=labels, value=duration
                    )
                )
        return RunMetricReceipt(observations=tuple(observations))

    @staticmethod
    def terminal(row: Run) -> RunMetricReceipt:
        """终态计数含成功/失败/取消/超时；端到端含排队、退避和人工等待。"""
        outcomes = {
            RunStatus.SUCCEEDED: Outcome.SUCCESS,
            RunStatus.FAILED: Outcome.ERROR,
            RunStatus.CANCELLED: Outcome.CANCELLED,
            RunStatus.TIMED_OUT: Outcome.TIMEOUT,
        }
        if row.kind not in RunKind or row.status not in outcomes:
            return RunMetricReceipt()
        labels = RunLabels(run_kind=RunKind(row.kind), outcome=outcomes[RunStatus(row.status)])
        observations = [Observation(name=MetricName.RUN_TERMINALS, labels=labels)]
        if row.completed_at is not None:
            duration = (aware(row.completed_at) - aware(row.created_at)).total_seconds()
            if duration >= 0:
                observations.append(
                    Observation(
                        name=MetricName.RUN_END_TO_END_SECONDS, labels=labels, value=duration
                    )
                )
        return RunMetricReceipt(observations=tuple(observations))
