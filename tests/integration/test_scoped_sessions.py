"""以真实派发证明测试扫描不会改变另一个租户的任务。"""

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from scoped_sessions import tenant_scoped_scans
from sqlalchemy import select
from test_core import core as core

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


async def test_scoped_dispatch_keeps_foreign_task_untouched_and_restores_factory(core):
    database, settings, actor = core
    runs = RunService(database, settings)
    command = GenericRunCommand(
        kind="SCHEDULE", scenario="test.scope", request_id=new_id(), snapshot={}, payload={}
    )
    own = await runs.submit_generic(command, actor)
    other = await persisted_actor(database, ActorFixtureOptions(
        tenant_id=f"scope-other-{new_id()}", permissions=actor.permissions,
    ))
    foreign = await runs.submit_generic(command, other)
    original_factory = database.sessions
    with tenant_scoped_scans(database, actor.tenant_id):
        selected = await runs.dispatchable(kind="SCHEDULE")
        assert selected == [own.uid]
        async with database.sessions() as session:
            assert await session.scalar(select(Run).where(Run.id == foreign.id)) is None
    assert database.sessions is original_factory
    async with database.sessions() as session:
        untouched = await session.get(Run, foreign.id)
        assert untouched is not None and untouched.last_dispatch_at is None
        assert untouched.status == RunStatus.QUEUED
        selected = await session.get(Run, own.id)
        assert selected.last_dispatch_at is not None
    await runs.cancel(foreign.uid, other)
    await runs.cancel(own.uid, actor)
