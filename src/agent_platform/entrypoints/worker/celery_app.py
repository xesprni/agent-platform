"""Celery 仅负责唤醒；固定 Beat tick 扫描应用数据库，禁用独立任务结果后端。"""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
import time
from typing import Final

from celery import Celery, current_app, signals
from pydantic import Field

from agent_platform.adapters.valkey_cluster import ValkeyBrokerTransport
from agent_platform.bootstrap.broker import BrokerOptions, TaskQueue
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.file_logging import configure_logging, stop_logging
from agent_platform.bootstrap.valkey import ValkeyClusterConfig
from agent_platform.entrypoints.worker.beat import BeatDefaults, DistributedBeatScheduler
from agent_platform.entrypoints.worker.consumer_health import register_consumer_health
from agent_platform.entrypoints.worker.dispatch import ControlDispatcher
from agent_platform.entrypoints.worker.execution import ProcessWorker, WorkerExecutor
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.diagnostics.logs import LogRole
from agent_platform.modules.runs.queue_metrics import QueueSamplingOptions, RunQueueSampler
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.observability.contracts import RunKind

logger = logging.getLogger(__name__)

_RUN_ROUTES: Final = {
    RunKind.RULE: ("agent_platform.rule", TaskQueue.RULE),
    RunKind.AGENT: ("agent_platform.agent", TaskQueue.AGENT),
    RunKind.SCHEDULE: ("agent_platform.scan", TaskQueue.RULE),
    RunKind.REPLAY: ("agent_platform.replay", TaskQueue.RULE),
}


class WorkerOptions(BrokerOptions):
    """Worker 部署预算均以秒配置；业务截止时间仍由应用库 run 决定。

    broker 可见性大于最长硬超时。queue_sample 的周期和整轮超时独立于 tick，
    只限制诊断采样，不能延长运行 deadline 或变成业务派发的重试条件。
    """

    dispatch_concurrency: int = Field(default=16, ge=1, le=64)
    dispatch_max_batches: int = Field(default=10, ge=1, le=100)
    tick_seconds: float = Field(default=5, ge=1, le=60)
    beat_lease_seconds: float = Field(default=BeatDefaults.LEASE_SECONDS, ge=3, le=300)
    queue_sample_interval_seconds: float = Field(default=30, ge=5, le=300)
    queue_sample_timeout_seconds: float = Field(default=2, ge=0.1, le=5)
    memory_cleanup_seconds: float = Field(default=60, ge=5, le=3600)
    memory_cleanup_batch_size: int = Field(default=100, ge=1, le=1000)
    memory_cleanup_timeout_seconds: float = Field(default=10, ge=1, le=60)
    hard_timeout_seconds: int = Field(default=90000, ge=60, le=172800)
    visibility_timeout_seconds: int = Field(default=90060, ge=120, le=259200)


settings = Settings()
options = WorkerOptions()
if options.visibility_timeout_seconds <= options.hard_timeout_seconds:
    raise ValueError("broker visibility_timeout 必须大于任务硬超时")
app = Celery("agent_platform", broker=settings.redis_url)
register_consumer_health(app)
if options.broker_cluster_enabled:
    ValkeyClusterConfig.validate_url(settings.redis_url)
    app.conf.broker_transport = ValkeyBrokerTransport.PATH
    if settings.redis_url.startswith("rediss://"):
        app.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": True}
app.conf.update(
    task_ignore_result=True,
    result_backend=None,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_acks_on_failure_or_timeout=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=5,
    broker_transport_options={
        **({"global_keyprefix": options.key_prefix} if options.broker_cluster_enabled else {}),
        "visibility_timeout": options.visibility_timeout_seconds,
        "socket_connect_timeout": 5,
        "socket_timeout": 5,
    },
    task_time_limit=options.hard_timeout_seconds,
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_default_queue=TaskQueue.CONTROL.value,
    task_routes={
        **{task: {"queue": queue.value} for task, queue in _RUN_ROUTES.values()},
        BeatDefaults.TASK: {"queue": TaskQueue.CONTROL.value},
    },
    beat_scheduler=DistributedBeatScheduler,
    agent_platform_beat_lease_seconds=options.beat_lease_seconds,
    beat_schedule={
        BeatDefaults.ENTRY: {"task": BeatDefaults.TASK, "schedule": options.tick_seconds}
    },
)
_process: ProcessWorker | None = None


async def _prepare_database() -> None:
    """父进程进入消费循环或首次调度前完成校验，预检池在 fork 前关闭。"""
    database = Database(settings)
    try:
        await database.prepare()
    finally:
        await database.close()


@signals.worker_init.connect
def configure_worker_logs(**kwargs: object) -> None:
    """在 prefork 前装配，文件锁在各子进程每次写入时独立获取。"""
    configure_logging(settings, LogRole.WORKER)


@signals.beat_init.connect
def configure_beat_logs(**kwargs: object) -> None:
    """调度器与执行进程使用不同的日志文件。"""
    configure_logging(settings, LogRole.BEAT)


@signals.worker_init.connect
@signals.beat_init.connect
def prepare_database(**kwargs: object) -> None:
    """Celery 信号会记录并忽略普通异常，必须让启动失败以非零状态退出。"""
    try:
        asyncio.run(_prepare_database())
    except Exception as error:
        from agent_platform.bootstrap.schema import SchemaError
        from agent_platform.shared.contracts import DomainError

        detail = str(error) if isinstance(error, SchemaError) else type(error).__name__
        if isinstance(error, DomainError):
            detail = error.message
        raise SystemExit(f"数据库启动检查失败：{detail}") from None


def process() -> ProcessWorker:
    """fork 后懒创建；solo 测试模式同样只使用一个循环。"""
    global _process
    if _process is None or _process.pid != os.getpid():
        _process = ProcessWorker()
    return _process


@signals.worker_process_init.connect
def worker_process_init(**kwargs: object) -> None:
    """信号中不访问网络，避免 Celery 四秒初始化限制。"""
    global _process
    # Celery 5.6 在 macOS spawn 下未填充 fast_trace_task 的进程局部缓存。
    # 使用 SDK 导出的初始化函数，Linux fork 重复调用亦保持同一应用注册表。
    from celery.app.trace import setup_worker_optimizations

    configure_logging(settings, LogRole.WORKER, announce=False)
    setup_worker_optimizations(current_app._get_current_object())
    _process = ProcessWorker()


@signals.worker_process_shutdown.connect
def worker_process_shutdown(**kwargs: object) -> None:
    """正常退出关闭资源；SIGKILL 由数据库 lease 恢复，不能依赖此信号。"""
    global _process
    if _process is not None and _process.pid == os.getpid():
        _process.loop.run(_process.close())
        _process.loop.close()
        _process = None
    stop_logging()


async def _execute(run_id: str, kind: str) -> None:
    worker = process()
    database, runtime = await worker.resources()
    await WorkerExecutor(database, worker.settings, runtime).execute(run_id, kind)


@app.task(name="agent_platform.rule", ignore_result=True)
def execute_rule(run_id: str) -> None:
    """任务参数只传权威 run_id，不传连接凭据或可变策略。"""
    process().loop.run(_execute(run_id, "RULE"))


@app.task(name="agent_platform.scan", ignore_result=True)
def execute_scan(run_id: str) -> None:
    process().loop.run(_execute(run_id, "SCHEDULE"))


@app.task(name="agent_platform.replay", ignore_result=True)
def execute_replay(run_id: str) -> None:
    process().loop.run(_execute(run_id, "REPLAY"))


async def _execute_agent(run_id: str) -> None:
    from agent_platform.modules.agents.worker import AgentWorker

    worker = process()
    database, runtime = await worker.resources()
    persistence = await worker.agent_persistence()
    await AgentWorker(database, worker.settings, runtime, persistence).execute(run_id)


@app.task(name="agent_platform.agent", ignore_result=True)
def execute_agent(run_id: str) -> None:
    process().loop.run(_execute_agent(run_id))


async def _cleanup_memory(worker: ProcessWorker) -> dict[str, int]:
    """每进程按周期有界扫描；清理失败不阻断规则补投和租约恢复。"""
    if time.monotonic() < worker.memory_cleanup_next_at:
        return {"memory_scanned": 0, "memory_deleted": 0}
    worker.memory_cleanup_next_at = time.monotonic() + options.memory_cleanup_seconds
    from agent_platform.adapters.agent_runtime.memory import (
        AgentMemoryCleaner,
        CleanupMemoryCommand,
    )

    try:
        async with asyncio.timeout(options.memory_cleanup_timeout_seconds):
            persistence = await worker.agent_persistence()
            if persistence.store is None:
                raise RuntimeError("Agent Store 未初始化")
            result = await AgentMemoryCleaner(persistence.store).sweep(
                CleanupMemoryCommand(
                    offset=worker.memory_cleanup_offset, limit=options.memory_cleanup_batch_size
                )
            )
        worker.memory_cleanup_offset = result.next_offset
        return {"memory_scanned": result.scanned, "memory_deleted": result.deleted}
    except Exception:
        logger.warning("Agent 记忆清理未完成，将在下个周期继续")
        return {"memory_scanned": 0, "memory_deleted": 0}


class CeleryTaskSender:
    """复用Celery已有socket/connect预算与retry=False，取消线程等待不保证撤回发送。"""

    async def send(self, kind: RunKind, run_id: str) -> None:
        name, queue = _RUN_ROUTES[kind]
        await asyncio.to_thread(app.send_task, name, args=[run_id], queue=queue.value, retry=False)


async def _control_tick() -> dict[str, int]:
    worker = process()
    database, runtime = await worker.resources()
    runs = RunService(database, worker.settings, metrics=runtime.metrics)
    recovered = await runs.recover_due()
    recovery_pending = await runs.mark_recovery_pending()
    scheduled = await ScheduleService(database, worker.settings).tick()
    if time.monotonic() >= worker.queue_sample_next_at:
        # 尝试前推进周期，失败时也不让每个 tick 重复施压；超时会取消查询并退出会话。
        worker.queue_sample_next_at = time.monotonic() + options.queue_sample_interval_seconds
        try:
            async with asyncio.timeout(options.queue_sample_timeout_seconds):
                await RunQueueSampler(
                    database,
                    runtime.metrics,
                    QueueSamplingOptions(
                        redispatch_seconds=worker.settings.dispatch_retry_seconds,
                    ),
                ).sample()
        except Exception:
            # 采样独立只读会话失败不阻断业务补投；旧样本按观察时间自然变为 stale。
            logger.warning("队列观测采样失败，本轮未更新指标")
    dispatched = await ControlDispatcher(
        runs,
        CeleryTaskSender(),
        runtime.metrics,
        concurrency=options.dispatch_concurrency,
        max_batches=options.dispatch_max_batches,
    ).dispatch()
    released = await ConversationService(database, worker.settings).reconcile_terminal()
    from agent_platform.modules.bots.collaboration import Collaboration

    try:
        await Collaboration(database).reconcile()
    except Exception:
        # 扫描本身失败也不能跳过原有内存与会话回收，下一轮再读取持久待办。
        logger.warning("助手协作回报扫描未完成，将按持久记录重试")
    memory = await _cleanup_memory(worker)
    from agent_platform.modules.agents.purge_worker import AgentThreadPurgeWorker

    purged_batches = 0
    try:
        persistence = await worker.agent_persistence()
        purged_batches = await AgentThreadPurgeWorker(database, persistence).sweep(limit=5)
    except Exception:
        # 清理进度已持久化；SDK/数据库临时失败不阻断下一轮业务派发。
        logger.warning("Agent 会话清理未完成，将按持久进度重试")
    return {
        **memory,
        "purged_batches": purged_batches,
        "scheduled": scheduled,
        "recovered": recovered,
        "recovery_pending": recovery_pending,
        "released_threads": released,
        "dispatched": dispatched,
    }


@app.task(name=BeatDefaults.TASK, ignore_result=True)
def control_tick() -> dict[str, int]:
    """多个 tick 重叠也由 MySQL 行锁和唯一键保护。"""
    return process().loop.run(_control_tick())
