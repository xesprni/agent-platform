"""真实MySQL提交/回滚与重试后的运行指标；计数不先于事务生效。"""
import pytest
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session
from test_core import core as core
from test_core import evaluation, published

from agent_platform.bootstrap.database import database_now
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import CompleteRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics

pytestmark = pytest.mark.integration


def metrics():
    return ProcessMetrics(role=ProcessRole.WORKER, instrumented=frozenset(MetricName))


def count(recorder, name):
    return sum(item.count for item in recorder.snapshot().series if item.name == name)


async def test_committed_claim_retry_and_terminal_are_not_double_counted(core):
    database, settings, actor = core
    policy, _ = await published(core)
    recorder = metrics()
    runs = RunService(database, settings, metrics=recorder)
    run = await runs.submit(evaluation(policy.scenario), actor)
    fail_commit = True

    def reject_commit(session):
        if fail_commit and session.bind is database.engine.sync_engine:
            raise RuntimeError("合成提交失败")

    event.listen(Session, "before_commit", reject_commit)
    try:
        with pytest.raises(RuntimeError, match="合成提交失败"):
            await runs.claim(run.uid)
        assert recorder.snapshot().series == ()
        assert (await runs.get(run.uid, actor)).status == RunStatus.QUEUED
        fail_commit = False
        claim = await runs.claim(run.uid)
        assert claim is not None and await runs.claim(run.uid) is None
        assert count(recorder, MetricName.RUN_FIRST_QUEUE_SECONDS) == 1
        assert count(recorder, MetricName.RUN_READY_WAIT_SECONDS) == 1
        await runs.fail(claim, DomainError("SOURCE_UNAVAILABLE", "合成临时错误"), retryable=True)
        assert count(recorder, MetricName.RUN_TERMINALS) == 0
        async with database.sessions.begin() as session:
            await session.execute(
                update(Run)
                .where(Run.id == run.id)
                .values(next_attempt_at=await database_now(session))
            )
        claim = await runs.claim(run.uid)
        assert claim is not None and claim.attempt == 2
        assert count(recorder, MetricName.RUN_FIRST_QUEUE_SECONDS) == 1
        assert count(recorder, MetricName.RUN_READY_WAIT_SECONDS) == 2
        outcome = CompleteRunCommand(
            result={"synthetic": True}, trace=[], bundle_digest=claim.bundle_digest
        )
        fail_commit = True
        with pytest.raises(RuntimeError, match="合成提交失败"):
            await runs.complete(claim, outcome)
        assert (await runs.get(run.uid, actor)).status == RunStatus.RUNNING
        assert count(recorder, MetricName.RUN_TERMINALS) == 0
        fail_commit = False
        await runs.complete(claim, outcome)
        with pytest.raises(DomainError, match="令牌"):
            await runs.complete(claim, outcome)
        assert count(recorder, MetricName.RUN_TERMINALS) == 1
        assert count(recorder, MetricName.RUN_END_TO_END_SECONDS) == 1
        assert (await runs.get(run.uid, actor)).status == RunStatus.SUCCEEDED
    finally:
        event.remove(Session, "before_commit", reject_commit)


async def test_cancel_timeout_and_late_diagnostics_only_observe_new_terminal(core):
    from datetime import timedelta

    database, settings, actor = core
    policy, _ = await published(core)
    recorder = metrics()
    runs = RunService(database, settings, metrics=recorder)
    cancelled = await runs.submit(evaluation(policy.scenario), actor)
    await runs.cancel(cancelled.uid, actor)
    await runs.cancel(cancelled.uid, actor)
    run = await runs.submit(evaluation(policy.scenario), actor)
    claim = await runs.claim(run.uid)
    assert claim is not None
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == run.id)
            .values(deadline=await database_now(session) - timedelta(seconds=1))
        )
    assert await runs.expire_owned(claim)
    assert await runs.expire_owned(claim, DomainError("QUERY_TIMEOUT", "迟到诊断"))
    assert not await runs.expire_owned(claim, DomainError("QUERY_TIMEOUT", "重复诊断"))
    terminal = [
        entry for entry in recorder.snapshot().series if entry.name == MetricName.RUN_TERMINALS
    ]
    assert {(item.labels[-1], item.total) for item in terminal} == {
        ("cancelled", 1),
        ("timeout", 1),
    }


async def test_worker_runtime_real_rule_execution_and_duplicate_message(core):
    database, settings, actor = core
    policy, _ = await published(core)
    runtime = Runtime(database, settings, role=ProcessRole.WORKER)
    try:
        runs = RunService(database, settings)
        run = await runs.submit(evaluation(policy.scenario), actor)
        worker = WorkerExecutor(database, settings, runtime)
        await worker.execute(run.uid)
        await worker.execute(run.uid)
        finished = await runs.get(run.uid, actor)
        assert finished.status == RunStatus.SUCCEEDED, finished.error
        assert count(runtime.metrics, MetricName.RUN_TERMINALS) == 1
        assert count(runtime.metrics, MetricName.RUN_FIRST_QUEUE_SECONDS) == 1
        assert count(runtime.metrics, MetricName.NODE_QUALITY) == 2
        assert runtime.metrics.snapshot().diagnostics.rejected == 0
    finally:
        await runtime.close()


async def test_agent_completion_shared_transaction_rollback_does_not_emit(core):
    from agent_run_fixtures import accepted_agent_run

    from agent_platform.adapters.agent_runtime.persistence import (
        AgentPersistenceFactory,
        PersistenceOptions,
    )
    from agent_platform.modules.agents.models import AgentMessage
    from agent_platform.modules.agents.worker import AgentWorker

    database, settings, actor = core
    run = await accepted_agent_run(core, scenario="metric-agent")
    runtime = Runtime(database, settings, role=ProcessRole.WORKER)
    persistence = AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url))
    worker = AgentWorker(database, settings, runtime, persistence)
    claim = await worker.runs.claim(run.uid, kind="AGENT")
    assert claim is not None
    fail_commit = True

    def reject_commit(session):
        if fail_commit and session.bind is database.engine.sync_engine:
            raise RuntimeError("合成消息提交失败")

    event.listen(Session, "before_commit", reject_commit)
    try:
        with pytest.raises(RuntimeError, match="合成消息提交失败"):
            await worker._complete(claim, {"content": "测试"}, "测试")
        assert count(runtime.metrics, MetricName.RUN_TERMINALS) == 0
        assert (await worker.runs.get(run.uid, actor)).status == RunStatus.RUNNING
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(AgentMessage).where(
                        AgentMessage.run_id == run.id, AgentMessage.role == "assistant"
                    )
                )
                is None
            )
        fail_commit = False
        await worker._complete(claim, {"content": "测试"}, "测试")
        with pytest.raises(DomainError, match="令牌"):
            await worker._complete(claim, {"content": "重复"}, "重复")
        assert count(runtime.metrics, MetricName.RUN_TERMINALS) == 1
        async with database.sessions() as session:
            messages = (
                await session.scalars(
                    select(AgentMessage).where(
                        AgentMessage.run_id == run.id, AgentMessage.role == "assistant"
                    )
                )
            ).all()
            assert len(messages) == 1
    finally:
        event.remove(Session, "before_commit", reject_commit)
        await runtime.close()


async def test_agent_gateway_publication_conflict_records_attempt(core):
    from agent_run_fixtures import accepted_agent_run
    from test_core import candidate

    from agent_platform.bootstrap.database import new_id
    from agent_platform.modules.agents.schemas import (
        AgentConfig,
        ResourcePermissions,
        ScopedToolOptions,
    )
    from agent_platform.modules.agents.tools.rules import RuleToolGateway
    from agent_platform.modules.changes.schemas import PublishCommand
    from agent_platform.modules.changes.service import RuleService

    database, settings, actor = core
    policy_id, first = await candidate(database, settings, actor)
    _, stale = await candidate(database, settings, actor, policy_id=policy_id)
    async with database.sessions() as session:
        await RuleService(session, settings).publish(
            first, PublishCommand(idempotency_key=new_id()), actor
        )
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.publish"]),
        permissions=ResourcePermissions(policy_ids=[policy_id]),
    )
    run = await accepted_agent_run(core, config, scenario="metric-agent-publication")
    runtime = Runtime(database, settings, role=ProcessRole.WORKER)
    try:
        claim = await RunService(database, settings).claim(run.uid, kind="AGENT")
        assert claim is not None
        gateway = RuleToolGateway(
            database, settings, runtime.policy_runner, metrics=runtime.metrics
        )
        with pytest.raises(DomainError) as failure:
            await gateway.run(
                "rules.publish", {"change_id": stale}, "metric-publish", claim, config
            )
        assert failure.value.code == "BASE_VERSION_CONFLICT"
        entries = [
            entry
            for entry in runtime.metrics.snapshot().series
            if entry.name == MetricName.PUBLICATION_CONFLICTS
        ]
        assert (
            len(entries) == 1
            and entries[0].total == 1
            and entries[0].labels == ("publish", "base_version")
        )
    finally:
        await runtime.close()
