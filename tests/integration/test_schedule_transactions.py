"""真实 MySQL 整笔重试：真实死锁，以及锁错误注入后的原子触发/审计回滚。"""

import asyncio
from datetime import datetime

import pytest
from asyncmy.errors import OperationalError as DriverOperationalError
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from test_schedules import definition
from test_schedules import isolated_schedule_scans as isolated_schedule_scans
from test_schedules import scheduled as scheduled

from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.models import Run
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.modules.schedules.schemas import ManualTriggerCommand, UpdateScheduleCommand
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.modules.schedules.transactions import ScheduleTransactionRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def lock_error(code: int) -> OperationalError:
    return OperationalError("synthetic-lock-test", None, DriverOperationalError(code, "合成锁冲突"))


async def test_real_mysql_deadlock_restarts_whole_transaction_with_new_session(scheduled):
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    left = await service.create(definition(policy.uid), actor)
    right = await service.create(definition(policy.uid), actor)
    events = [asyncio.Event(), asyncio.Event()]
    sessions = [[], []]
    runner = ScheduleTransactionRunner(database, settings)

    async def contestant(index, first_id, second_id):
        async def transaction(session):
            sessions[index].append(session)
            first = await session.scalar(
                select(Schedule).where(Schedule.uid == first_id).with_for_update()
            )
            if len(sessions[index]) == 1:
                events[index].set()
                await events[1 - index].wait()
            second = await session.scalar(
                select(Schedule).where(Schedule.uid == second_id).with_for_update()
            )
            first.revision += 1
            second.revision += 1

        await runner.run(transaction)

    async with asyncio.timeout(10):
        await asyncio.gather(
            contestant(0, left["id"], right["id"]), contestant(1, right["id"], left["id"])
        )
    assert sorted(len(group) for group in sessions) == [1, 2]
    retried = next(group for group in sessions if len(group) == 2)
    assert retried[0] is not retried[1]
    async with database.sessions() as session:
        revisions = (
            await session.scalars(
                select(Schedule.revision).where(Schedule.uid.in_([left["id"], right["id"]]))
            )
        ).all()
    assert revisions == [3, 3]


@pytest.mark.parametrize("code", [1205, 1213])
@pytest.mark.parametrize("entrypoint", ["manual", "tick"])
async def test_trigger_retry_rolls_back_run_trigger_and_audit(
    isolated_schedule_scans, monkeypatch, code, entrypoint
):
    database, settings, actor, policy = isolated_schedule_scans
    service = ScheduleService(database, settings)
    row = await service.create(definition(policy.uid), actor)
    original = service._accept
    sessions = []

    async def accept_then_fail(session, schedule, request):
        sessions.append(session)
        result = await original(session, schedule, request)
        if len(sessions) == 1:
            await session.flush()
            raise lock_error(code)
        return result

    monkeypatch.setattr(service, "_accept", accept_then_fail)
    if entrypoint == "manual":
        command = ManualTriggerCommand(idempotency_key="retry-window", reason="锁冲突回归验证")
        first = await service.trigger(row["id"], command, actor)
        repeated = await service.trigger(row["id"], command, actor)
        assert first["id"] == repeated["id"]
    else:
        async with database.sessions.begin() as session:
            await session.execute(
                update(Schedule)
                .where(Schedule.uid == row["id"])
                .values(next_run_at=datetime(2000, 1, 1), effective_at=datetime(2000, 1, 1))
            )
        assert await service.tick(limit=1) == 1
    assert len(sessions) == 2 and sessions[0] is not sessions[1]
    async with database.sessions() as session:
        accepted = await session.scalar(
            select(func.count())
            .select_from(ScheduleTrigger)
            .where(ScheduleTrigger.schedule_id == select(Schedule.id).where(Schedule.uid == row["id"]).scalar_subquery(), ScheduleTrigger.status == "ACCEPTED")
        )
        runs = await session.scalar(
            select(func.count())
            .select_from(Run)
            .where(Run.inputs["schedule_id"].as_string() == row["id"])
        )
        audits = await session.scalar(
            select(func.count())
            .select_from(AuditRecord)
            .where(AuditRecord.resource_id == row["id"], AuditRecord.action == "schedule.trigger")
        )
    assert (accepted, runs, audits) == (1, 1, 1)


@pytest.mark.parametrize(
    ("code", "expected_attempts"), [(1213, 3), (1205, 3), (2006, 1), (1045, 1)]
)
async def test_only_lock_errors_retry_and_attempts_are_bounded(scheduled, code, expected_attempts):
    database, settings, actor, policy = scheduled
    sessions = []

    async def failing(session):
        sessions.append(session)
        raise lock_error(code)

    with pytest.raises(OperationalError):
        await ScheduleTransactionRunner(database, settings).run(failing)
    assert len(sessions) == expected_attempts
    assert len({id(session) for session in sessions}) == expected_attempts


async def test_schedule_cas_is_not_retried_as_lock_error(scheduled, monkeypatch):
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    row = await service.create(definition(policy.uid), actor)
    await service.update(
        row["id"], UpdateScheduleCommand(expected_revision=1, name="新的计划名称"), actor
    )
    calls = 0
    original = service.get_row

    async def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(service, "get_row", counted)
    with pytest.raises(DomainError) as caught:
        await service.update(
            row["id"], UpdateScheduleCommand(expected_revision=1, name="过期的计划名称"), actor
        )
    assert caught.value.code == "REVISION_CONFLICT"
    assert calls == 1
