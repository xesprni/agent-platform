"""验证受理的锁、查询形状、回滚边界和有界派发。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import mysql

from agent_platform.entrypoints.container_start import ContainerOptions
from agent_platform.entrypoints.worker.dispatch import ControlDispatcher, ImmediateDispatch
from agent_platform.modules.agents.models import AgentThread
from agent_platform.modules.applications.budgets import ApplicationBudgetService, BucketCharge
from agent_platform.modules.applications.evaluations import ApplicationEvaluationService
from agent_platform.modules.applications.models import RunAccessContext
from agent_platform.modules.deliveries.destination_binding import DestinationBindings
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.registry import NullMetrics


def test_control_indexes_and_shard_totals():
    indexes = {
        index.name: tuple(index.columns.keys())
        for model in (Run, AgentThread, RunAccessContext)
        for index in model.__table__.indexes
    }
    assert indexes["ix_run_access_deadline_tenant_app"] == (
        "deadline",
        "tenant_id",
        "application_id",
        "run_id",
    )
    assert indexes["ix_run_status_lease"] == ("status", "lease_until", "kind", "id")
    assert indexes["ix_run_kind_status_deadline"] == ("kind", "status", "deadline")
    assert indexes["ix_agent_thread_active_run"] == ("active_run_id",)
    charge = BucketCharge(key="global:api", rate=12000, capacity=1000)
    shards = [
        ApplicationBudgetService._shard(charge, i) for i in range(ApplicationBudgetService.SHARDS)
    ]
    assert len({shard.key for shard in shards}) == len(shards)
    assert sum(shard.rate for shard in shards) == charge.rate
    assert sum(shard.capacity for shard in shards) == charge.capacity


@pytest.mark.parametrize("counts", [(0, 0, 10), (10000, 0, 0), (1000, 1000, 0)])
async def test_single_aggregate_after_commit_gate(counts):
    session = AsyncMock()
    session.get_bind = Mock(return_value=SimpleNamespace(dialect=mysql.dialect()))
    session.execute.return_value = SimpleNamespace(one=lambda: counts)
    access = SimpleNamespace(
        actor=SimpleNamespace(tenant_id="tenant"),
        application_id=1,
        budgets=SimpleNamespace(max_concurrent=10),
    )
    with pytest.raises(DomainError, match="并发上限"):
        await ApplicationEvaluationService._check_capacity(session, access, 1)
    statements = [
        str(call.args[0].compile(dialect=mysql.dialect()))
        for call in session.execute.await_args_list
    ]
    assert len(statements) == 2 and "ON DUPLICATE KEY UPDATE" in statements[0]
    assert statements[1].count("count(") == 3 and statements[1].count("CASE WHEN") == 2


async def test_destination_shared_lock():
    session = AsyncMock()
    session.execute.return_value = SimpleNamespace(all=lambda: [])
    with pytest.raises(DomainError, match="投递目标不存在"):
        await DestinationBindings.freeze(
            session, {"outputs": [{"destination_id": str(uuid4())}]}, "t"
        )
    statement = session.execute.await_args.args[0]
    assert "LOCK IN SHARE MODE" in str(statement.compile(dialect=mysql.dialect()))


async def test_submit_wakes_only_after_commit():
    session = AsyncMock()
    database = Mock()
    database.sessions.return_value.__aenter__ = AsyncMock(return_value=session)
    database.sessions.return_value.__aexit__ = AsyncMock(return_value=False)
    service = RunService(database, Mock())
    service.accept_evaluation = AsyncMock(
        return_value=SimpleNamespace(kind="RULE", uid="id", status="QUEUED")
    )
    session.commit.side_effect = RuntimeError("rollback")
    with pytest.raises(RuntimeError):
        await service.submit(Mock(), Mock())
    database.wake_run.assert_not_called()
    session.commit.side_effect = None
    await service.submit(Mock(), Mock())
    database.wake_run.assert_called_once_with("RULE", "id")


async def test_bounded_drain_and_failed_wakeup():
    active = peak = 0

    async def send(kind, run_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1

    runs = AsyncMock()
    runs.dispatchable.side_effect = lambda kind: ["id"] * 100 if kind == "RULE" else []
    dispatcher = ControlDispatcher(runs, SimpleNamespace(send=send), NullMetrics(), max_batches=2)
    assert await dispatcher.dispatch() == 200
    assert peak == 16
    immediate = ImmediateDispatch(SimpleNamespace(send=AsyncMock(side_effect=OSError())), 1)
    immediate.submit("RULE", "first")
    immediate.submit("RULE", "second")
    assert len(immediate.pending) == 1
    await asyncio.gather(*immediate.pending)
    await immediate.close()


def test_default_worker_isolation(monkeypatch):
    monkeypatch.delenv("AGENT_PLATFORM_WORKER_CONCURRENCY", raising=False)
    assert ContainerOptions().split_workers
    monkeypatch.setenv("AGENT_PLATFORM_WORKER_CONCURRENCY", "3")
    monkeypatch.setenv("AGENT_PLATFORM_WORKER_AGENT_CONCURRENCY", "4")
    assert ContainerOptions().split_workers
