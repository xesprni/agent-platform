"""真实 MySQL 与 Worker/Runner 的兜底终态、fencing 和查询一致性。"""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from test_core import bundle as base_bundle
from test_core import core as core
from test_core import isolated_recovery_sweep as isolated_recovery_sweep

from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.read_models import public_run_result
from agent_platform.modules.runs.replay import ReplayService
from agent_platform.modules.runs.schemas import CompleteRunCommand, GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import ClassifiedExecutionError, FailureOrigin

pytestmark = pytest.mark.integration


def fixed_bundle(*, wrong_output=False):
    raw = base_bundle()
    if wrong_output:
        raw["graph"]["nodes"][0]["config"]["expressions"] = {"score": '"wrong"'}
    raw["output_schema"] = {
        "type": "object",
        "required": ["score"],
        "properties": {"score": {"type": "integer"}},
    }
    raw["fallback"] = {"result": {"score": -1}}
    return raw


async def accepted(core, *, snapshot=None, payload=None, kind="SIMULATION", deadline=30):
    database, settings, actor = core
    runs = RunService(database, settings)
    row = await runs.submit_generic(
        GenericRunCommand(
            kind=kind,
            mode=kind,
            request_id=new_id(),
            business_id="fallback-validation",
            scenario="fallback.validation",
            payload=payload or {},
            snapshot=snapshot or fixed_bundle(),
            max_attempts=2,
            deadline_seconds=deadline,
        ),
        actor,
    )
    return runs, row


async def expire(database, row, *, deadline=True):
    async with database.sessions.begin() as session:
        values = {"lease_until": utcnow() - timedelta(seconds=1)}
        if deadline:
            values["deadline"] = utcnow() - timedelta(seconds=1)
        await session.execute(update(Run).where(Run.id == row.id).values(**values))


async def test_retry_exhaustion_freezes_fallback_and_rejects_stale_write(core):
    database, _, actor = core
    runs, row = await accepted(core)
    first = await runs.claim(row.uid, kind="SIMULATION")
    await runs.fail(
        first, EvaluationError("SOURCE_UNAVAILABLE", "合成暂时错误", []), retryable=True
    )
    interim = await runs.get(row.uid, actor)
    assert interim.status == RunStatus.RETRY_WAIT and interim.fallback_result is None
    async with database.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == row.id).values(next_attempt_at=utcnow()))
    second = await runs.claim(row.uid, kind="SIMULATION")
    await runs.fail(
        second, EvaluationError("SOURCE_UNAVAILABLE", "合成暂时错误", []), retryable=True
    )
    result = await runs.get(row.uid, actor)
    assert result.status == RunStatus.FAILED and result.result is None
    assert result.fallback_result == {"score": -1}
    assert result.error["code"] == "SOURCE_UNAVAILABLE"
    completed = result.completed_at
    with pytest.raises(DomainError):
        await runs.fail(first, EvaluationError("EXECUTION_ERROR", "迟到错误", []))
    with pytest.raises(DomainError):
        await runs.complete(
            second,
            CompleteRunCommand(result={"score": 9}, trace=[], bundle_digest=second.bundle_digest),
        )
    persisted = await runs.get(row.uid, actor)
    assert persisted.completed_at == completed and persisted.fallback_result == {"score": -1}
    public = public_run_result(persisted, None)
    assert public.result is None and public.effective_result == {"score": -1}
    assert public.result_source == "FALLBACK"


@pytest.mark.parametrize("path", ["claim", "dispatch", "owner", "recovery", "lease_exhausted"])
async def test_all_timeout_and_lease_terminal_paths_are_consistent(isolated_recovery_sweep, path):
    database, _, actor = isolated_recovery_sweep
    runs, row = await accepted(isolated_recovery_sweep)
    claim = None
    if path in {"owner", "recovery", "lease_exhausted"}:
        claim = await runs.claim(row.uid, kind="SIMULATION")
    await expire(database, row, deadline=path != "lease_exhausted")
    if path == "claim":
        assert await runs.claim(row.uid, kind="SIMULATION") is None
    elif path == "dispatch":
        assert row.uid not in await runs.dispatchable(kind="SIMULATION")
    elif path == "owner":
        assert await runs.expire_owned(claim)
    else:
        if path == "lease_exhausted":
            async with database.sessions.begin() as session:
                await session.execute(update(Run).where(Run.id == row.id).values(max_attempts=1))
        await runs.recover_due()
    result = await runs.get(row.uid, actor)
    assert result.status == (RunStatus.FAILED if path == "lease_exhausted" else RunStatus.TIMED_OUT)
    assert result.result is None and result.fallback_result == {"score": -1}
    if claim:
        assert not await runs.expire_owned(claim)


@pytest.mark.parametrize(
    "origin",
    [
        FailureOrigin.INPUT,
        FailureOrigin.AUTHORIZATION,
        FailureOrigin.INTEGRITY,
        FailureOrigin.UNKNOWN,
    ],
)
async def test_non_execution_failure_never_consumes_fallback(core, origin):
    _, _, actor = core
    runs, row = await accepted(core)
    claim = await runs.claim(row.uid, kind="SIMULATION")
    await runs.fail(
        claim, ClassifiedExecutionError(DomainError("TYPE_MISMATCH", "同码不同阶段"), origin)
    )
    result = await runs.get(row.uid, actor)
    assert result.status == RunStatus.FAILED and result.fallback_result is None


@pytest.mark.parametrize("case", ["success", "cancel", "unconfigured"])
async def test_success_cancellation_and_unconfigured_behavior(core, case):
    _, _, actor = core
    raw = fixed_bundle()
    if case == "unconfigured":
        del raw["fallback"]
    runs, row = await accepted(core, snapshot=raw)
    claim = await runs.claim(row.uid, kind="SIMULATION")
    if case == "success":
        await runs.complete(
            claim,
            CompleteRunCommand(result={"score": 1}, trace=[], bundle_digest=claim.bundle_digest),
        )
    elif case == "cancel":
        await runs.cancel(row.uid, actor)
    else:
        await runs.fail(claim, EvaluationError("EXECUTION_ERROR", "执行失败", []))
    assert (await runs.get(row.uid, actor)).fallback_result is None


@pytest.mark.parametrize("case", ["input", "output", "revoked", "corrupt"])
async def test_actual_worker_classifies_boundary_failures(core, case):
    database, settings, actor = core
    raw = fixed_bundle(wrong_output=case == "output")
    if case == "input":
        raw["input_schema"] = {"type": "object", "required": ["needed"]}
    runs, row = await accepted(core, snapshot=raw)
    if case in {"revoked", "corrupt"}:
        async with database.sessions.begin() as session:
            if case == "revoked":
                await session.execute(
                    update(Identity).where(Identity.id == actor.internal_id).values(enabled=False)
                )
            else:
                await session.execute(
                    update(Run)
                    .where(Run.id == row.id)
                    .values(bundle={**raw, "fallback": {"result": {"score": -2}}})
                )
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(row.uid, kind="SIMULATION")
    finally:
        await runtime.close()
    result = await runs.get(row.uid, actor)
    assert result.status == RunStatus.FAILED
    assert result.fallback_result == ({"score": -1} if case == "output" else None)
    if case in {"input", "output"}:
        assert result.error["code"] == "TYPE_MISMATCH"


@pytest.mark.parametrize("entrypoint", ["worker", "simulation"])
async def test_actual_timeout_and_simulation_reread(core, entrypoint):
    class SlowExpressions(EmbeddedZenExecutor):
        async def expressions(self, expressions, inputs):
            await asyncio.sleep(5)
            return await super().expressions(expressions, inputs)

    database, settings, actor = core
    runs, row = await accepted(core, deadline=1)
    runner = PolicyRunner(expressions=SlowExpressions())
    simulation = SimulationService(database, settings, runner)
    if entrypoint == "worker":
        runtime = Runtime(database, settings)
        runtime.policy_runner = runner
        try:
            await WorkerExecutor(database, settings, runtime).execute(row.uid, kind="SIMULATION")
        finally:
            await runtime.close()
    else:
        first = await simulation.execute(row.uid, actor)
        assert first == await simulation.execute(row.uid, actor)
        assert first["result_source"] == "FALLBACK" and first["status"] == "TIMED_OUT"
    result = await runs.get(row.uid, actor)
    assert result.status == RunStatus.TIMED_OUT and result.result is None
    assert result.fallback_result == {"score": -1} and result.error["code"] == "DEADLINE_EXCEEDED"
    assert result.trace[0]["status"] == "ERROR"


async def test_simulation_and_replay_show_fallback_without_delivery(core):
    database, settings, actor = core
    runs, source = await accepted(core)
    await SimulationService(database, settings, PolicyRunner()).execute(source.uid, actor)
    _, simulation = await accepted(core, snapshot=fixed_bundle(wrong_output=True))
    service = SimulationService(database, settings, PolicyRunner())
    first = await service.execute(simulation.uid, actor)
    assert first == await service.execute(simulation.uid, actor)
    assert first["status"] == "FAILED" and first["effective_result"] == {"score": -1}
    _, replay = await accepted(
        core,
        kind="REPLAY",
        snapshot=fixed_bundle(wrong_output=True),
        payload={"source_run_id": source.uid},
    )
    report = await ReplayService(database, settings).execute(replay.uid, actor)
    assert report["status"] == "FAILED" and report["result_source"] == "FALLBACK"
    assert report["behavior_changed"] is None and report["effective_result_changed"] is True
    assert report["source_effective_result"] == {"score": 1}
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(ResultDelivery.id).where(
                    ResultDelivery.run_id.in_([simulation.id, replay.id])
                )
            )
            is None
        )


async def test_worker_sdk_exception_is_safe_execution_failure(core):
    class BrokenExpressions(EmbeddedZenExecutor):
        async def expressions(self, expressions, inputs):
            raise RuntimeError("不得写入运行错误的底层正文")

    database, settings, actor = core
    runs, row = await accepted(core)
    runtime = Runtime(database, settings)
    runtime.policy_runner = PolicyRunner(expressions=BrokenExpressions())
    try:
        await WorkerExecutor(database, settings, runtime).execute(row.uid, kind="SIMULATION")
    finally:
        await runtime.close()
    failed = await runs.get(row.uid, actor)
    assert failed.status == RunStatus.FAILED and failed.fallback_result == {"score": -1}
    assert failed.error["code"] == "EXECUTION_ERROR" and "底层正文" not in str(failed.error)


async def test_replay_missing_snapshot_is_not_hidden_by_fallback(core):
    database, settings, actor = core
    runs, source = await accepted(core)
    await SimulationService(database, settings, PolicyRunner()).execute(source.uid, actor)
    raw = fixed_bundle()
    raw["graph"] = {
        "nodes": [
            {"id": "data", "kind": "data", "config": {"operation_ref": "source"}},
            {
                "id": "output",
                "kind": "output",
                "bindings": {"score": "nodes.data.score"},
                "config": {
                    "input_schema": {
                        "type": "object",
                        "properties": {"score": {"type": "integer", "x-feature-unit": "1"}},
                    }
                },
            },
        ]
    }
    raw["operations"] = {
        "source": {
            "connection_ref": "source",
            "path": "/score",
            "outputs": {"score": "score"},
            "features": {
                "score": {
                    "value_schema": {"type": "integer"},
                    "unit": "1",
                    "window": {"kind": "none"},
                    "missing": "fail",
                    "freshness": {"kind": "bounded", "max_age_seconds": 60},
                    "temporal": {
                        "kind": "source",
                        "event_time_path": "event",
                        "available_at_path": "available",
                        "watermark_path": "watermark",
                    },
                }
            },
        }
    }
    raw["connections"] = {
        "source": {
            "id": "source",
            "revision": 1,
            "kind": "http",
            "config": {"base_url": "https://fixture.invalid"},
        }
    }
    _, replay = await accepted(
        core, kind="REPLAY", snapshot=raw, payload={"source_run_id": source.uid}
    )
    report = await ReplayService(database, settings).execute(replay.uid, actor)
    assert report["status"] == RunStatus.FAILED and report["error"]["code"] == "SNAPSHOT_MISSING"
    assert report["fallback_result"] is None and report["result_source"] == "NONE"
    assert report["coverage"]["status"] == "INCOMPLETE"
