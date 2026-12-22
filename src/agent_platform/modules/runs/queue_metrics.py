"""控制进程的有界队列样本；投影索引范围前缀，不扫描/count完整运行表。"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from agent_platform.bootstrap.database import Database, database_now
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.shared.observability.contracts import (
    MetricName,
    MetricsRecorder,
    Observation,
    Outcome,
    RunKind,
    RunLabels,
)


class QueueSamplingOptions(BaseModel):
    """每种状态最多250条样本加1条截断探测；总投影行数不超过2008。"""

    model_config = ConfigDict(frozen=True, extra="forbid")
    per_status: int = Field(default=250, ge=1, le=250)
    redispatch_seconds: int = Field(default=15, ge=1, le=300)


class DispatchKinds:
    """与控制任务路由一致，模拟由同步用例拥有，不由control补投。"""

    VALUES: Final = (RunKind.RULE, RunKind.AGENT, RunKind.SCHEDULE, RunKind.REPLAY)
    STATUSES: Final = (RunStatus.QUEUED, RunStatus.RETRY_WAIT)


@dataclass(frozen=True, kw_only=True)
class QueueSample:
    """每kind的两种状态样本合计；truncated时只是已观察下界，不是总体估计。"""

    kind: RunKind
    ready: int
    never_dispatched: int
    redispatch_due: int
    truncated: bool


class RunQueueSampler:
    """仅内部控制入口使用；不对用户暴露跨租户统计，不保留ID或输入。"""

    def __init__(
        self, database: Database, recorder: MetricsRecorder, options: QueueSamplingOptions
    ) -> None:
        self.database, self.recorder, self.options = database, recorder, options

    async def sample(self) -> tuple[QueueSample, ...]:
        """8个索引范围查询，最多2008行；全部读取成功后才发出本轮gauges。

        对每kind/status等值过滤并按next_attempt_at取前缀，匹配ix_run_dispatch。
        deadline过滤留在有界内存中，避免数据库为跳过过期行而无限扫描；被旧过期
        行挤占时样本可能是0且truncated=true，这不是空队列。两个状态分别取最旧
        样本，只给合计下界，不声称均匀抽样或全局最旧500条。
        """
        samples = []
        async with self.database.sessions() as session:
            now = await database_now(session)
            retry_before = now - timedelta(seconds=self.options.redispatch_seconds)
            for kind in DispatchKinds.VALUES:
                ready = never = due = 0
                truncated = False
                for status in DispatchKinds.STATUSES:
                    rows = (
                        await session.execute(
                            select(Run.deadline, Run.last_dispatch_at)
                            .where(
                                Run.kind == kind, Run.status == status, Run.next_attempt_at <= now
                            )
                            .order_by(Run.next_attempt_at)
                            .limit(self.options.per_status + 1)
                        )
                    ).all()
                    truncated = truncated or len(rows) > self.options.per_status
                    for row in rows[: self.options.per_status]:
                        if row.deadline is not None and row.deadline <= now:
                            continue
                        ready += 1
                        if row.last_dispatch_at is None:
                            never += 1
                        elif row.last_dispatch_at <= retry_before:
                            due += 1
                samples.append(
                    QueueSample(
                        kind=kind,
                        ready=ready,
                        never_dispatched=never,
                        redispatch_due=due,
                        truncated=truncated,
                    )
                )
        for sample in samples:
            labels = RunLabels(run_kind=sample.kind, outcome=Outcome.UNKNOWN)
            for name, value in (
                (MetricName.READY_UNCLAIMED_SAMPLE, sample.ready),
                (MetricName.NEVER_DISPATCHED_SAMPLE, sample.never_dispatched),
                (MetricName.REDISPATCH_DUE_SAMPLE, sample.redispatch_due),
                (MetricName.QUEUE_SAMPLE_TRUNCATED, int(sample.truncated)),
            ):
                self.recorder.observe(Observation(name=name, labels=labels, value=value))
        return tuple(samples)
