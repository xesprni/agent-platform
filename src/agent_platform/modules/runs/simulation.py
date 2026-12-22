"""模拟使用正式 Compiler/Runner 和数据库证据，禁止修改线上版本指针。"""

import asyncio
from dataclasses import dataclass
from typing import Any

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.runs.business_identity import BusinessId
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.results import project_run_result
from agent_platform.modules.runs.schemas import CompleteRunCommand, GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder


@dataclass(frozen=True, kw_only=True)
class SimulationTarget:
    """从候选复制的固定视图，外部 I/O 期间不持有 ORM 事务。"""

    id: str
    policy_id: str
    bundle: dict[str, Any]
    revision: int = 1


class SimulationService:
    """执行结果标明 SIMULATION；返回含特征的 trace，故必须独立授权 data.read。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        runner: PolicyRunner,
        *,
        metrics: MetricsRecorder | None = None,
    ) -> None:
        self.metrics = metrics
        self.database = database
        self.settings = settings
        self.runner = runner

    async def evaluate(
        self,
        target: SimulationTarget,
        inputs: dict[str, Any],
        actor: Actor,
        *,
        business_id: BusinessId,
    ) -> dict[str, object]:
        """用显式业务编号创建模拟；预算不超过租约，失败仍保留已接受记录。"""
        actor.require(Permission.EXECUTE)
        actor.require(Permission.DATA_READ)
        plan = await asyncio.to_thread(PolicyCompiler().compile_snapshot, target.bundle)
        runs = RunService(self.database, self.settings, metrics=self.metrics)
        run = await runs.submit_generic(
            GenericRunCommand(
                kind="SIMULATION",
                mode="SIMULATION",
                request_id=new_id(),
                business_id=business_id,
                scenario=f"simulate:{target.id}",
                policy_id=target.policy_id,
                candidate_change_id=target.id,
                candidate_revision=target.revision,
                payload=inputs,
                snapshot=plan.snapshot,
                deadline_seconds=self.settings.run_lease_seconds,
            ),
            actor,
        )
        return await self.execute(run.uid, actor)

    async def execute(self, run_id: str, actor: Actor) -> dict[str, object]:
        """执行已接受的固定模拟任务；供工具收据在同事务接受后调用，重放不会创建新运行。"""
        actor.require(Permission.EXECUTE)
        actor.require(Permission.DATA_READ)
        runs = RunService(self.database, self.settings, metrics=self.metrics)
        run = await runs.get(run_id, actor)
        if run.kind != "SIMULATION":
            raise DomainError("INVALID_SIMULATION", "目标不是模拟运行")
        claim = await runs.claim(run_id, kind="SIMULATION")
        if claim is None:
            run = await runs.get(run_id, actor)
            if run.status == "SUCCEEDED":
                return self._response(run)
            if run.status in {"FAILED", "TIMED_OUT", "CANCELLED"}:
                return self._response(run)
            raise DomainError("SIMULATION_IN_PROGRESS", "模拟正在执行，请稍后重试同一工具调用", 409)
        try:
            plan = await asyncio.to_thread(
                PolicyCompiler().compile_snapshot, claim.bundle, claim.bundle_digest
            )
            result = await self.runner.evaluate(
                plan,
                claim.inputs,
                claim.context,
                DbSnapshotStore(self.database, claim, self.settings.payload_max_bytes),
            )
            await runs.complete(
                claim,
                CompleteRunCommand(
                    result=result.result, trace=result.trace, bundle_digest=result.bundle_digest
                ),
            )
            return self._response(await runs.get(run_id, actor))
        except asyncio.CancelledError:
            await runs.cancel(run_id, actor)
            raise
        except DomainError as error:
            try:
                await runs.fail(claim, error)
            except DomainError as stale:
                if stale.code != "STALE_ATTEMPT":
                    raise
                await runs.expire_owned(claim, error)
            failed = await runs.get(run_id, actor)
            if failed.fallback_result is not None:
                return self._response(failed)
            raise

    @staticmethod
    def _response(run: Run) -> dict[str, object]:
        """首轮和重读共享固定投影；不把兜底转换为成功证据。"""
        effective = project_run_result(run.result, run.fallback_result)
        response: dict[str, object] = {
            "run_id": run.uid,
            "business_id": getattr(run, "business_id", None),
            "status": run.status,
            "trace": run.trace,
            "fallback_result": run.fallback_result,
            "effective_result": effective.effective_result,
            "result_source": effective.result_source,
        }
        if run.status == RunStatus.SUCCEEDED:
            response.update(result=run.result, bundle_digest=run.bundle_digest)
        else:
            response.update(status=run.status, error=run.error)
            if run.fallback_result is not None:
                response.update(result=run.result, bundle_digest=run.bundle_digest)
        return response
