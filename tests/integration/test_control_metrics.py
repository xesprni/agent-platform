"""真实MySQL的控制事务观测与有界样本；测试专属ORM会话隔离本项租户。"""

from datetime import timedelta

import pytest
from sqlalchemy import event, inspect, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria
from test_core import core as core

from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.queue_metrics import QueueSamplingOptions, RunQueueSampler
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics

pytestmark = pytest.mark.integration


@pytest.fixture
async def isolated_control(core):
    """只在测试会话加租户WHERE，避免control全局扫描修改其他合成验收数据。"""
    database, settings, actor = core

    class ScopedSession(Session):
        pass

    def restrict(state):
        if state.is_select:
            state.statement = state.statement.options(
                with_loader_criteria(Run, Run.tenant_id == actor.tenant_id)
            )

    event.listen(ScopedSession, "do_orm_execute", restrict)
    original = database.sessions
    database.sessions = async_sessionmaker(
        database.engine, expire_on_commit=False, sync_session_class=ScopedSession
    )
    metrics = ProcessMetrics(role=ProcessRole.CONTROL, instrumented=frozenset(MetricName))
    try:
        yield database, settings, actor, metrics, ScopedSession
    finally:
        database.sessions = original
        event.remove(ScopedSession, "do_orm_execute", restrict)


async def accepted(env):
    database, settings, actor, metrics, _ = env
    return await RunService(database, settings, metrics=metrics).submit_generic(
        GenericRunCommand(
            kind="SCHEDULE",
            scenario="control-metrics",
            request_id=new_id(),
            snapshot={},
            payload={},
        ),
        actor,
    )


def terminals(metrics):
    return sum(s.total for s in metrics.snapshot().series if s.name == MetricName.RUN_TERMINALS)


@pytest.mark.parametrize("expiry", ["attempts", "deadline"])
async def test_dispatch_and_lease_scanner_emit_only_after_commit(isolated_control, expiry):
    database, settings, actor, metrics, session_class = isolated_control
    runs = RunService(database, settings, metrics=metrics)
    expired = await accepted(isolated_control)
    selected = await accepted(isolated_control)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id == expired.id).values(deadline=utcnow() - timedelta(seconds=1))
        )
    reject = True

    def fail_commit(session):
        if reject:
            raise RuntimeError("合成控制提交失败")

    event.listen(session_class, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="合成控制提交失败"):
            await runs.dispatchable(kind="SCHEDULE")
        assert metrics.snapshot().series == ()
        assert (await runs.get(expired.uid, actor)).status == RunStatus.QUEUED
        reject = False
        assert await runs.dispatchable(kind="SCHEDULE") == [selected.uid]
        assert await runs.dispatchable(kind="SCHEDULE") == []
        assert terminals(metrics) == 1
        selected_series = [
            s for s in metrics.snapshot().series if s.name == MetricName.DISPATCH_SELECTED
        ]
        assert len(selected_series) == 1 and selected_series[0].total == 1
        claim = await runs.claim(selected.uid, kind="SCHEDULE")
        assert claim is not None
        async with database.sessions.begin() as session:
            values = {"lease_until": utcnow() - timedelta(seconds=1), "max_attempts": 1}
            if expiry == "deadline":
                values["deadline"] = utcnow() - timedelta(seconds=1)
            await session.execute(update(Run).where(Run.id == selected.id).values(**values))
        reject = True
        with pytest.raises(RuntimeError, match="合成控制提交失败"):
            await runs.recover_due()
        assert terminals(metrics) == 1
        reject = False
        assert await runs.recover_due() == 1
        assert await runs.recover_due() == 0
        assert terminals(metrics) == 2
        expected = RunStatus.FAILED if expiry == "attempts" else RunStatus.TIMED_OUT
        assert (await runs.get(selected.uid, actor)).status == expected
    finally:
        event.remove(session_class, "before_commit", fail_commit)


async def test_queue_sample_bounds_zero_and_real_index(isolated_control):
    database, settings, _, metrics, _ = isolated_control
    rows = [await accepted(isolated_control) for _ in range(6)]
    now = utcnow()
    async with database.sessions.begin() as session:
        for index, row in enumerate(rows):
            await session.execute(
                update(Run)
                .where(Run.id == row.id)
                .values(
                    status=RunStatus.QUEUED if index < 3 else RunStatus.RETRY_WAIT,
                    next_attempt_at=now - timedelta(seconds=20 - index),
                    deadline=now + timedelta(seconds=100),
                    last_dispatch_at=now - timedelta(seconds=30) if index >= 3 else None,
                )
            )
    statements = []

    def observe_query(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT") and "FROM run" in statement:
            statements.append(statement)

    event.listen(database.engine.sync_engine, "before_cursor_execute", observe_query)
    try:
        samples = await RunQueueSampler(
            database, metrics, QueueSamplingOptions(per_status=2)
        ).sample()
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", observe_query)
    sample = next(s for s in samples if s.kind == "SCHEDULE")
    assert (
        sample.ready == 4
        and sample.never_dispatched == 2
        and sample.redispatch_due == 2
        and sample.truncated
    )
    assert len(statements) == 8
    assert all(
        "LIMIT" in statement and "ORDER BY run.next_attempt_at" in statement
        for statement in statements
    )
    assert all(
        "run.bundle" not in statement and "count(" not in statement.lower()
        for statement in statements
    )
    async with database.engine.connect() as connection:
        indexes = await connection.run_sync(lambda sync: inspect(sync).get_indexes("run"))
    dispatch_index = next(item for item in indexes if item["name"] == "ix_run_dispatch")
    assert dispatch_index["column_names"][:3] == ["kind", "status", "next_attempt_at"]
    # 两分支的样本前缀被过期项占满，仍有未读 ready 项；零下界不能被解释为空队列。
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id.in_([rows[index].id for index in (0, 1, 3, 4)]))
            .values(deadline=now - timedelta(seconds=1))
        )
    crowded = await RunQueueSampler(database, metrics, QueueSamplingOptions(per_status=2)).sample()
    crowded_sample = next(s for s in crowded if s.kind == "SCHEDULE")
    assert crowded_sample.ready == 0 and crowded_sample.truncated
    # 采样不改变事实；移走本项所有ready记录后最新gauge应变0，不能保留旧非零值。
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id.in_([row.id for row in rows]))
            .values(next_attempt_at=now + timedelta(hours=1))
        )
    samples = await RunQueueSampler(database, metrics, QueueSamplingOptions(per_status=2)).sample()
    assert all(s.ready == 0 and not s.truncated for s in samples)
    gauges = [
        s
        for s in metrics.snapshot().series
        if s.name in {MetricName.READY_UNCLAIMED_SAMPLE, MetricName.QUEUE_SAMPLE_TRUNCATED}
    ]
    assert len(gauges) == 8 and all(s.value == 0 for s in gauges)
