"""embedded工作负载编排：正式接受/执行/核验，有限并发与有界自有资源清理。"""

from __future__ import annotations

import asyncio
import hashlib
import os
import random
import time
from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue
from sqlalchemy import func, select, update

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.runs.environment import RuntimeEnvironmentCollector
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.runs.schemas import EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricName, Outcome
from agent_platform.shared.request_context import request_trace_id
from tools.load_validation.config import Limits, LoadOptions, checked_database_url
from tools.load_validation.evidence import EvidenceReader
from tools.load_validation.fixtures import ExperimentFixture
from tools.load_validation.report import ReportWriter, Sample, summarize
from tools.load_validation.sources import DelaySource

ROOT = Path(__file__).resolve().parents[2]


class _PhaseStopped(ValueError):
    """有限阶段内部中止信号；TaskGroup 负责取消并等待同组工作任务退出。"""


def code_digest() -> str:
    """仅摘要产品Python与本工具；不读取环境文件、凭据或运行产物。"""
    digest = hashlib.sha256()
    for directory in (ROOT / "src", ROOT / "tools/load_validation"):
        for path in sorted(directory.rglob("*.py")):
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


class LoadExperiment:
    """独占随机租户，复用真实Runtime；不会调用全局dispatch/recover或共享worker。"""

    def __init__(self, options: LoadOptions) -> None:
        self.options = options
        self.settings = Settings().model_copy(
            update={"run_deadline_seconds": options.run_deadline_seconds, "run_max_attempts": 1}
        )
        self.url = checked_database_url(self.settings.database_url, options)
        self.writer = ReportWriter(ROOT / "artifacts/performance" / new_id())
        self.database = Database(self.settings)
        self.runtime = Runtime(self.database, self.settings)
        self.fixture = ExperimentFixture(self.database, self.settings, self.writer)
        self.source = DelaySource(options.delay_ms)
        self.runs = RunService(self.database, self.settings, metrics=self.runtime.metrics)
        self.worker = WorkerExecutor(self.database, self.settings, self.runtime)
        self.evidence = EvidenceReader(self.database, self.fixture.actor.tenant_id, options)
        self.samples: list[Sample] = []
        self.inputs: dict[str, int] = {}
        self.measured_seconds = 0.0
        self.measured_started: str | None = None
        self.measured_ended: str | None = None
        self.pool_before: dict = {}
        self.pool_after: dict = {}
        self.metrics_before: dict = {}
        self.metrics_after: dict = {}
        self.http_before = 0
        self.http_after = 0
        self.aborted: str | None = None
        self.cleanup_complete = False
        self.source_hash = code_digest()
        self.fixture.manifest.update(
            {
                "options": options.model_dump(mode="json"),
                "source_sha256": self.source_hash,
                "environment": RuntimeEnvironmentCollector().capture().model_dump(mode="json"),
                "cpu_count": os.cpu_count(),
                "started_at": datetime.now(UTC).isoformat(),
                "platform_pool": {
                    "pool_size": self.settings.db_pool_size,
                    "max_overflow": self.settings.db_max_overflow,
                },
                "max_attempts": 1,
            }
        )
        self.fixture.checkpoint()

    def _checkpoint(self) -> None:
        self.fixture.manifest["run_ids"] = [
            sample.run_id for sample in self.samples if sample.run_id
        ]
        self.fixture.manifest["request_ids"] = [sample.request_id for sample in self.samples]
        self.fixture.checkpoint()

    async def execute(self) -> Path:
        """总wall覆盖准备、预热、测量；finally另给固定20秒清理预算。"""
        try:
            async with asyncio.timeout(self.options.wall_seconds):
                async with self.database.sessions() as session:
                    self.fixture.manifest["platform_server_version"] = await session.scalar(
                        select(func.version())
                    )
                http_url = await self.source.start()
                await self.fixture.prepare(self.options, self.url, http_url)
                await self._phase("warmup", self.options.warmup)
                if any(not sample.evidence_verified for sample in self.samples):
                    raise ValueError("warmup_failed")
                self.pool_before = self.runtime.pools.metrics(self.fixture.actor.tenant_id)
                self.metrics_before = self.runtime.metrics.snapshot().model_dump(mode="json")
                self.http_before = self.source.calls
                started = time.monotonic()
                self.measured_started = datetime.now(UTC).isoformat()
                try:
                    await self._phase("measured", self.options.measured)
                finally:
                    self.measured_seconds = time.monotonic() - started
                    self.measured_ended = datetime.now(UTC).isoformat()
                    self.pool_after = self.runtime.pools.metrics(self.fixture.actor.tenant_id)
                    self.metrics_after = self.runtime.metrics.snapshot().model_dump(mode="json")
                    self.http_after = self.source.calls
                if code_digest() != self.source_hash:
                    raise ValueError("code_changed_during_measurement")
                if any(self.metrics_after.get("diagnostics", {}).values()):
                    raise ValueError("metrics_incomplete")
                measured = [sample for sample in self.samples if sample.phase == "measured"]
                if not all(sample.evidence_verified for sample in measured):
                    raise ValueError("measurement_evidence_failed")
                if (
                    self.http_after - self.http_before != self.options.measured
                    or self.pool_after["source_calls"] - self.pool_before.get("source_calls", 0)
                    != self.options.measured * 2
                ):
                    raise ValueError("source_counts_mismatch")
        except TimeoutError:
            self.aborted = "wall_budget_exhausted"
        except asyncio.CancelledError:
            self.aborted = "interrupted"
            raise
        except Exception as error:
            # 不复制驱动/输入异常正文到公开报告，受控内部原因允许明确显示。
            self.aborted = (
                str(error)
                if isinstance(error, ValueError)
                and str(error)
                in {
                    "warmup_failed",
                    "code_changed_during_measurement",
                    "metrics_incomplete",
                    "measurement_evidence_failed",
                    "source_counts_mismatch",
                    "consecutive_errors",
                    "source_timeout",
                    "SOURCE_ERROR",
                }
                else type(error).__name__
            )
        finally:
            await self._cleanup()
            self._report()
        return self.writer.directory

    async def _phase(self, phase: str, count: int) -> None:
        """有界 worker 与单个健康监测；中止后不补样，取消只作用于本组。

        每次提交前/样本后检查，阻塞中的任务另由50ms协作式轮询保护。
        检测后取消并等待已派任务退出；不声称可抢占同步原生计算。
        """
        pending = iter(range(count))
        failures = 0
        worker_count = min(self.options.concurrency, count)
        workers_done = asyncio.Event()
        stop_reason: str | None = None
        randomizer = random.Random(self.options.seed + (0 if phase == "measured" else 1))
        values = [randomizer.randrange(1, 100) for _ in range(count)]

        async def consume() -> None:
            nonlocal failures, worker_count, stop_reason
            try:
                while stop_reason is None:
                    self._check_health()
                    index = next(pending, None)
                    if index is None:
                        return
                    sample = Sample.model_validate(
                        {
                            "phase": phase,
                            "index": index,
                            "request_id": f"{self.fixture.experiment_id}:{phase}:{index}",
                        }
                    )
                    self.samples.append(sample)
                    self.inputs[sample.request_id] = values[index]
                    self._checkpoint()
                    await self._one(sample, values[index])
                    self._check_health()
                    if sample.error_family == "source_timeout":
                        raise _PhaseStopped("source_timeout")
                    failures = 0 if sample.evidence_verified else failures + 1
                    if failures >= Limits.CONSECUTIVE_ERRORS:
                        raise _PhaseStopped("consecutive_errors")
            except _PhaseStopped as error:
                # 在 TaskGroup 取消被调度前封住其他 worker 的下一次提交。
                stop_reason = str(error)
                raise
            finally:
                worker_count -= 1
                if worker_count == 0:
                    workers_done.set()

        async def monitor() -> None:
            nonlocal stop_reason
            try:
                while not workers_done.is_set():
                    self._check_health()
                    try:
                        async with asyncio.timeout(Limits.HEALTH_CHECK_SECONDS):
                            await workers_done.wait()
                    except TimeoutError:
                        pass
            except _PhaseStopped as error:
                stop_reason = str(error)
                raise

        self._check_health()
        if worker_count == 0:
            return
        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(worker_count):
                    group.create_task(consume())
                group.create_task(monitor())
        except* _PhaseStopped:
            pass
        if stop_reason is not None:
            raise ValueError(stop_reason)

    def _check_health(self) -> None:
        """仅检查本实验进程有限内存快照；任一失真或池超时立即停止新负载。"""
        snapshot = self.runtime.metrics.snapshot()
        if (
            not snapshot.enabled
            or not snapshot.owner_valid
            or any(snapshot.diagnostics.model_dump().values())
        ):
            raise _PhaseStopped("metrics_incomplete")
        if any(
            series.name == MetricName.POOL_WAIT_SECONDS
            and series.labels[-1] == Outcome.TIMEOUT.value
            for series in snapshot.series
        ):
            raise _PhaseStopped("source_timeout")
        if any(
            series.name == MetricName.SOURCE_CALLS and series.labels[-1] == Outcome.ERROR.value
            for series in snapshot.series
        ):
            # 驱动可能将连接超时归为通用源错误；工具保守停压，不重分类产品异常。
            raise _PhaseStopped("SOURCE_ERROR")

    async def _one(self, sample: Sample, value: int) -> None:
        started = time.monotonic()
        token = request_trace_id.set(new_id())
        try:
            run = await self.runs.submit(
                EvaluationCommand(
                    request_id=sample.request_id,
                    business_id=f"{Limits.SYNTHETIC_BUSINESS_ID_PREFIX}{sample.request_id}",
                    scenario=self.fixture.scenario,
                    subject_id="synthetic",
                    event_time=datetime(2026, 1, 1, tzinfo=UTC),
                    data={"sample": value},
                ),
                self.fixture.actor,
            )
            sample.run_id, sample.status = run.id, run.status
            self._checkpoint()
            await self.worker.execute(run.id)
            await self.evidence.refresh(sample, value)
        except asyncio.CancelledError:
            sample.error_family = "cancelled_by_budget"
            raise
        except DomainError as error:
            sample.error_family = (
                "source_timeout" if error.code in Limits.SOURCE_TIMEOUT_CODES else "domain_error"
            )
        except Exception:
            sample.error_family = "unexpected_error"
        finally:
            sample.service_seconds = time.monotonic() - started
            request_trace_id.reset(token)

    async def _cleanup_runs(self) -> None:
        """对预先登记请求恢复接受事实；测量后取消单列，不回填窗口完成数。"""
        async with self.database.sessions() as session:
            rows = (
                list(
                    await session.scalars(
                        select(Run)
                        .where(
                            Run.tenant_id == self.fixture.actor.tenant_id,
                            Run.request_id.in_([sample.request_id for sample in self.samples]),
                        )
                        .limit(self.options.measured + self.options.warmup)
                    )
                )
                if self.samples
                else []
            )
        by_request = {row.request_id: row for row in rows}
        for sample in self.samples:
            row = by_request.get(sample.request_id)
            if row is None:
                continue
            if sample.run_id is None:
                sample.run_id = row.id
                sample.status = "ACCEPTED_UNOBSERVED"
            if row.status not in TERMINAL_STATUSES:
                await self.runs.cancel(row.id, self.fixture.actor)
            cleanup_sample = sample.model_copy()
            await self.evidence.refresh(cleanup_sample, self.inputs[sample.request_id])
            sample.cleanup_status = cleanup_sample.status

    async def _disable_resources(self) -> None:
        """停用精确身份后处理连接；即使运行取消失败也独立尝试撤回新执行权限。"""
        async with self.database.sessions.begin() as session:
            await session.execute(
                update(Identity)
                .where(
                    Identity.id == self.fixture.actor.id,
                    Identity.tenant_id == self.fixture.actor.tenant_id,
                )
                .values(enabled=False)
            )
        # create的commit成功但响应取消时，用本实验随机租户恢复最多2个连接ID。
        async with self.database.sessions() as session:
            owned_ids = list(
                await session.scalars(
                    select(Connection.id)
                    .where(Connection.tenant_id == self.fixture.actor.tenant_id)
                    .limit(3)
                )
            )
        if len(owned_ids) > 2:
            raise ValueError("unexpected_owned_connection_count")
        self.fixture.connection_ids = owned_ids
        self._checkpoint()
        for connection_id in owned_ids:
            async with self.database.sessions() as session:
                await ConnectionService(session, self.settings).set_enabled(
                    connection_id, False, self.fixture.actor
                )
        async with self.database.sessions() as session:
            enabled = await session.scalar(
                select(func.count())
                .select_from(Connection)
                .where(
                    Connection.id.in_(owned_ids),
                    Connection.tenant_id == self.fixture.actor.tenant_id,
                    Connection.enabled.is_(True),
                )
            )
            identity = await session.get(Identity, self.fixture.actor.id)
        if enabled or (identity and identity.enabled):
            raise ValueError("resource_disable_verification_failed")

    async def _cleanup(self) -> None:
        """5个独立步骤各4秒；前项失败不跳过其余资源，不删除审计或证据。"""
        errors: list[JsonValue] = []
        for name, action in (
            ("runs", self._cleanup_runs),
            ("disable", self._disable_resources),
            ("runtime", self.runtime.close),
            ("http", self.source.close),
            ("database", self.database.close),
        ):
            try:
                async with asyncio.timeout(Limits.CLEANUP_SECONDS / 5):
                    await action()
            except Exception as error:
                errors.append(f"{name}:{type(error).__name__}")
        pools = self.runtime.pools.metrics(self.fixture.actor.tenant_id)
        if pools["pools"] or pools["leases"] or self.source.tasks:
            errors.append("resources_still_open")
        self.cleanup_complete = not errors
        self.fixture.manifest["cleanup"] = {
            "status": "complete" if not errors else "partial",
            "errors": errors,
            "pools_after_close": pools,
            "http_tasks_remaining": len(self.source.tasks),
            "evidence_retained": True,
            "identity_and_connections_disabled": not errors,
        }
        self._checkpoint()

    def _report(self) -> None:
        measured = [sample for sample in self.samples if sample.phase == "measured"]
        summary = summarize(measured, self.options.measured, self.measured_seconds)
        self.fixture.manifest.update(
            {
                "status": "aborted" if self.aborted else "completed",
                "abort_reason": self.aborted,
                "ended_at": datetime.now(UTC).isoformat(),
                "measured_started_at": self.measured_started,
                "measured_ended_at": self.measured_ended,
                "summary": summary,
                "worker_environment": self.evidence.worker_environment,
                "source_server_version": self.evidence.source_version,
                "source_sha256_after": code_digest(),
                "http_calls_measured": self.http_after - self.http_before,
                "pool_before": self.pool_before,
                "pool_after": self.pool_after,
                "warmup_summary": summarize(
                    [sample for sample in self.samples if sample.phase == "warmup"],
                    self.options.warmup,
                    0,
                ),
            }
        )
        self._checkpoint()
        self.writer.samples(self.samples)
        self.writer.write_json(
            "metrics.json",
            {
                "scope": "单进程累计快照，比较同instance增量，不求和",
                "before": self.metrics_before,
                "after": self.metrics_after,
            },
        )
        counts = summary["counts"]
        self.writer.write_text(
            "report.md",
            f"# 本机合成负载报告\n\n状态：{self.fixture.manifest['status']}；模式：embedded。\n\n规则数 {self.options.rulesets}，HTTP 延迟 {self.options.delay_ms} ms，并发 {self.options.concurrency}；预热 {self.options.warmup} 次另列，不进入测量分位。\n\n测量窗口 {self.measured_seconds:.6f} 秒；计数 `{counts}`。\n\n完成吞吐 = completed / window_seconds = {summary['completed_per_second']} 次/秒；成功吞吐 = success / window_seconds = {summary['successful_per_second']} 次/秒。\n\n成功端到端秒：`{summary['success_end_to_end_seconds']}`。\n\n全部终态端到端秒：`{summary['all_terminal_end_to_end_seconds']}`。\n\np分位使用 sorted[ceil(p*n)-1]；median标准中位数。n<100的p99接近最大观测，不构成SLA。未知耗时为null。service耗时包含提交、执行、证据查询；平台DB端到端来自Run权威时间。\n\n每run四个data节点共享一次SQL和一次HTTP，每个真实ZEN规则均核对输出及引擎trace。源SQL只查绑定字面量与VERSION()，与平台同物理MySQL、不同池，不代表业务表扫描/生产容量。API、公网、Celery/Broker延迟未测。\n\n源请求与池数据见manifest，O02快照见metrics.json，只属于该进程。清理状态：`{self.fixture.manifest['cleanup']}`。审计/Run/数据证据保留；合成身份与连接停用。\n",
        )
