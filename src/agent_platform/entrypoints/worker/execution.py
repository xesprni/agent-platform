"""Worker 用例适配；一个子进程的全部任务共用稳定 asyncio.Runner 和资源。"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_platform.adapters.agent_runtime.persistence import AgentPersistenceFactory

from sqlalchemy import select

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.replay import ReplaySnapshotStore
from agent_platform.modules.runs.schemas import CompleteRunCommand, RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.modules.schedules.scan import DataScanRunner
from agent_platform.orchestration.policy_runner import (
    EvaluationOutcome,
    PolicyRunner,
    RunnerOptions,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.errors import ExecutionFailurePolicy
from agent_platform.shared.observability.contracts import ProcessRole
from agent_platform.shared.request_context import write_event

logger = logging.getLogger(__name__)


class WorkerExecutor:
    """入口不重新实现业务状态机，统一 claim/heartbeat/fail/complete。"""

    RETRYABLE_CODES = ExecutionFailurePolicy.RETRYABLE_CODES

    def __init__(self, database: Database, settings: Settings, runtime: Runtime) -> None:
        self.database, self.settings, self.runtime = database, settings, runtime
        self.runs = RunService(database, settings, metrics=runtime.metrics)

    async def execute(self, run_id: str, kind: str = "RULE") -> None:
        """重复消息未取得 claim 即返回；取消/过期令牌不能写入结果。"""
        claim = await self.runs.claim(run_id, kind=kind)
        if claim is None:
            return
        computation = asyncio.create_task(self._evaluate(claim, kind))
        heartbeat = asyncio.create_task(self._heartbeat(claim, computation))
        try:
            outcome = await computation
            await self.runs.complete(
                claim,
                CompleteRunCommand(
                    result=outcome.result, trace=outcome.trace, bundle_digest=outcome.bundle_digest
                ),
            )
        except DomainError as error:
            with suppress(DomainError):
                await self._fail_or_expire(
                    claim, error, retryable=error.code in self.RETRYABLE_CODES
                )
        except asyncio.CancelledError:
            computation.cancel()
            await asyncio.gather(computation, return_exceptions=True)
            with suppress(DomainError):
                await self._fail_or_expire(
                    claim, DomainError("WORKER_CANCELLED", "Worker 执行已取消"), retryable=True
                )
            raise
        except Exception:
            # 不把 SDK/驱动异常正文写入含可能秘密的业务错误响应。
            # 求值内异常由 Runner 标注；此处也可能是授权/编译/提交异常，不能泛化兜底。
            logger.error("后台任务异常", extra={"run_id": run_id, "kind": kind})
            with suppress(DomainError):
                await self._fail_or_expire(claim, DomainError("EXECUTION_ERROR", "后台执行失败"))
        finally:
            heartbeat.cancel()
            computation.cancel()
            await asyncio.gather(heartbeat, computation, return_exceptions=True)
            write_event(
                logger,
                "run.attempt.finished",
                {
                    "run_id": claim.run_id,
                    "attempt": claim.attempt,
                    "trace_id": claim.request_trace_id,
                },
            )

    async def _fail_or_expire(
        self, claim: RunClaim, error: DomainError, *, retryable: bool = False
    ) -> None:
        """普通失败走严格 fence，到期后仅收同 attempt 的有界诊断，不提交迟到结果。"""
        try:
            await self.runs.fail(claim, error, retryable=retryable)
        except DomainError as stale:
            if stale.code != "STALE_ATTEMPT":
                raise
            await self.runs.expire_owned(claim, error)

    async def _heartbeat(
        self, claim: RunClaim, computation: asyncio.Task[EvaluationOutcome]
    ) -> None:
        try:
            while True:
                await asyncio.sleep(max(self.settings.run_lease_seconds / 3, 0.1))
                await self.runs.heartbeat(claim)
        except asyncio.CancelledError:
            raise
        except Exception:
            # 数据库不可确认租约时停止消费；失去 fencing 的任务由权威恢复处理。
            computation.cancel()

    async def _authorized(self, claim: RunClaim) -> RunClaim:
        await ApplicationExecutionGuard(self.database).check(claim.context)
        async with self.database.sessions() as session:
            identity = await session.scalar(
                select(Identity).where(
                    Identity.uid == parse_public_uid(claim.context.actor_id),
                    Identity.tenant_id == claim.context.tenant_id,
                    Identity.enabled.is_(True),
                )
            )
            if identity is None:
                raise DomainError("IDENTITY_DISABLED", "执行身份已停用", 403)
            current = await AuthorizationReader(session).actor(identity)
            actor = current.model_copy(
                update={"permissions": current.permissions & claim.context.permissions}
            )
            actor.require(Permission.EXECUTE)
            if (
                claim.bundle.get("operations")
                or "scan" in claim.bundle
                or "source_run_id" in claim.inputs
            ):
                actor.require(Permission.DATA_READ)
            # 当前权限仅用于撤权校验，快照标识继续使用接受时固定的权限维度。
            return claim

    async def _evaluate(self, original: RunClaim, kind: str) -> EvaluationOutcome:
        claim = await self._authorized(original)
        if kind == "SCHEDULE":
            result = await DataScanRunner(
                self.database, self.settings, self.runtime.connectors
            ).evaluate(claim)
            return EvaluationOutcome(result=result, trace=[], bundle_digest=claim.bundle_digest)
        plan = await asyncio.to_thread(
            PolicyCompiler().compile_snapshot, claim.bundle, claim.bundle_digest
        )
        if kind == "REPLAY":
            async with self.database.sessions() as session:
                source = await session.scalar(
                    select(Run).where(
                        Run.uid == parse_public_uid(str(claim.inputs["source_run_id"])),
                        Run.tenant_id == claim.context.tenant_id,
                    )
                )
                if source is None:
                    raise DomainError("REPLAY_SOURCE_UNAVAILABLE", "回放来源已不可用")
                source_actor_uid = await session.scalar(
                    select(Identity.uid).where(Identity.id == source.actor_id)
                )
                if source_actor_uid is None:
                    raise DomainError("IDENTITY_NOT_FOUND", "来源身份不存在", 404)
                context = replace(
                    claim.context,
                    actor_id=source_actor_uid,
                    permissions=frozenset(source.permissions),
                    as_of_time=aware(source.as_of_time),
                )
                inputs = source.inputs
            return await PolicyRunner(
                options=RunnerOptions(replay=True), metrics=self.runtime.metrics
            ).evaluate(
                plan,
                inputs,
                context,
                ReplaySnapshotStore(self.database, claim, source.id),
            )
        return await self.runtime.policy_runner.evaluate(
            plan, claim.inputs, claim.context, DbSnapshotStore(self.database, claim)
        )


class ProcessWorker:
    """Celery prefork 子进程局部运行时；只在 fork 后创建 asyncio 和数据库池。"""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.loop = asyncio.Runner()
        self.settings = Settings()
        self.database: Database | None = None
        self.runtime: Runtime | None = None
        self._metrics_task: asyncio.Task[None] | None = None
        self._persistence: AgentPersistenceFactory | None = None
        self.memory_cleanup_offset = 0
        self.memory_cleanup_next_at = 0.0
        self.queue_sample_next_at = 0.0

    async def resources(self) -> tuple[Database, Runtime]:
        """在所属事件循环首次需要时装配，不连接父进程资源。"""
        if os.getpid() != self.pid:
            raise RuntimeError("Worker 资源不能跨 fork 使用")
        if self.database is None:
            self.database = Database(self.settings)
            self.runtime = Runtime(self.database, self.settings, role=ProcessRole.WORKER)
            self.runtime.start_metrics()
            self.runtime.pools.set_process_role("worker")
            self._metrics_task = asyncio.create_task(self._collect_pool_metrics())
        if self.runtime is None:
            raise RuntimeError("Worker 运行时未初始化")
        return self.database, self.runtime

    async def _collect_pool_metrics(self) -> None:
        """只在子进程事件循环运行时采集；任务间循环暂停不伪装为持续心跳。"""
        if self.runtime is None:
            return
        while True:
            await asyncio.sleep(self.runtime.pools.metrics_interval_seconds)
            try:
                self.runtime.pools.emit_metrics()
            except Exception:
                logger.warning("连接池指标输出失败，不影响业务任务")

    async def agent_persistence(self) -> AgentPersistenceFactory:
        """Agent 队列按需创建独立 SDK 原生池，不在普通规则进程预占连接。"""
        from agent_platform.adapters.agent_runtime.persistence import (
            AgentPersistenceFactory,
            PersistenceOptions,
        )

        if self._persistence is None:
            _, runtime = await self.resources()
            candidate = AgentPersistenceFactory(
                PersistenceOptions(database_url=self.settings.database_url), metrics=runtime.metrics
            )
            await candidate.open()
            self._persistence = candidate
        return self._persistence

    async def close(self) -> None:
        """Celery 子进程正常退出前关闭所属池，硬杀场景交给恢复扫描。"""
        if self._metrics_task is not None:
            self._metrics_task.cancel()
            await asyncio.gather(self._metrics_task, return_exceptions=True)
            self._metrics_task = None
        if self._persistence is not None:
            await self._persistence.close()
        if self.runtime is not None:
            await self.runtime.close()
        if self.database is not None:
            await self.database.close()
