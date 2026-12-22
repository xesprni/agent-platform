"""真实MySQL验证不限时Agent仍受短租约、取消、恢复及回执fence约束。"""

import os
from datetime import timedelta

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from scoped_sessions import tenant_scoped_scans
from sqlalchemy import select
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.connections.doris_schemas import DatabaseToolContext
from agent_platform.modules.connections.execution_receipts import ExecutionReceiptStore
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.queue_metrics import QueueSamplingOptions, RunQueueSampler
from agent_platform.modules.runs.read_models import public_run_result
from agent_platform.modules.runs.schemas import AgentRecoveryCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import RunKind
from agent_platform.shared.observability.registry import NullMetrics

pytestmark = pytest.mark.integration


@pytest.fixture
async def unlimited_core():
    """每项独立真实租户；全局控制扫描另由租户专属Session隔离。"""
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if expected_port is None or not expected_port.isdigit():
        pytest.skip("需要显式隔离测试数据库端口AGENT_PLATFORM_TEST_MYSQL_PORT")
    settings = Settings().model_copy(update={"bootstrap_tenant_id": f"unlimited-{new_id()}"})
    if make_url(settings.database_url).port != int(expected_port):
        pytest.skip("实际数据库端口不匹配测试声明，拒绝写入测试事实")
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=settings.bootstrap_tenant_id, is_admin=True)
    )
    yield database, settings, actor
    await database.close()


def config_without_deadline() -> AgentConfig:
    config = AgentConfig()
    config.execution.timeout_seconds = None
    return config


async def test_unlimited_dispatch_claim_heartbeat_receipt_and_cancel(unlimited_core):
    database, settings, actor = unlimited_core
    run = await accepted_agent_run(unlimited_core, config_without_deadline(), scenario="infinite")
    assert run.deadline is None
    assert public_run_result(run, None).model_dump(mode="json")["deadline"] is None
    service = RunService(database, settings)
    with tenant_scoped_scans(database, actor.tenant_id):
        samples = await RunQueueSampler(database, NullMetrics(), QueueSamplingOptions()).sample()
        assert next(sample for sample in samples if sample.kind == RunKind.AGENT).ready == 1
        assert await service.dispatchable(kind="AGENT") == [run.uid]
        claim = await service.claim(run.uid, kind="AGENT")
        assert claim is not None and claim.context.deadline is None
        await service.heartbeat(claim)
        async with database.sessions.begin() as session:
            current = await RunService.fenced(session, claim)
            now = await database_now(session)
            assert current.lease_until is not None
            assert now < current.lease_until <= now + timedelta(seconds=settings.run_lease_seconds)
            receipt_parent = await ExecutionReceiptStore.active(
                session,
                DatabaseToolContext(
                    execution=claim.context, tool_call_id="no-source-call", bindings=()
                ),
            )
            assert receipt_parent.id == run.id
        assert await service.expire_owned(claim) is False
        assert await service.mark_recovery_pending() == 0
        assert (await service.get(run.uid, actor)).status == RunStatus.RUNNING
        await service.cancel(run.uid, actor)
        with pytest.raises(DomainError) as stopped:
            await service.heartbeat(claim)
        assert stopped.value.code == "STALE_ATTEMPT"
        assert (await service.get(run.uid, actor)).status == RunStatus.CANCELLED


async def test_unlimited_lease_expiry_requires_recovery_and_preserves_fence(unlimited_core):
    database, settings, actor = unlimited_core
    run = await accepted_agent_run(unlimited_core, config_without_deadline(), scenario="recovery")
    service = RunService(database, settings)
    first = await service.claim(run.uid, kind="AGENT")
    assert first is not None
    # 没有启动SDK writer；直接操控本租户租约仅用于验证核心状态机。
    async with database.sessions.begin() as session:
        row = await session.get(Run, run.id)
        row.lease_until = await database_now(session) - timedelta(seconds=1)
    with tenant_scoped_scans(database, actor.tenant_id):
        assert await service.mark_recovery_pending() == 1
    assert (await service.get(run.uid, actor)).status == RunStatus.RECOVERY_PENDING
    assert await service.claim(run.uid, kind="AGENT") is None
    async with database.sessions.begin() as session:
        await service.recover_agent_in_transaction(
            session,
            AgentRecoveryCommand(
                run_id=run.uid,
                expected_attempt=first.attempt,
                action="resume",
                remaining_seconds=None,
            ),
            actor,
        )
    second = await service.claim(run.uid, kind="AGENT")
    assert second is not None and second.attempt == first.attempt + 1
    assert second.context.deadline is None
    with pytest.raises(DomainError) as stale:
        await service.heartbeat(first)
    assert stale.value.code == "STALE_ATTEMPT"
    await service.heartbeat(second)
    await service.cancel(run.uid, actor)


async def test_unlimited_approval_resume_and_finite_timeout_remain_distinct(unlimited_core):
    database, settings, actor = unlimited_core
    service = RunService(database, settings)
    run = await accepted_agent_run(unlimited_core, config_without_deadline(), scenario="approval")
    first = await service.claim(run.uid, kind="AGENT")
    assert first is not None
    await service.pause(first, {"reason": "等待审核"})
    await service.resume(run.uid, actor, None)
    second = await service.claim(run.uid, kind="AGENT")
    assert second is not None and second.context.deadline is None
    assert second.attempt == first.attempt + 1
    await service.cancel(run.uid, actor)
    finite = await accepted_agent_run(unlimited_core, AgentConfig(), scenario="finite")
    assert finite.deadline is not None
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.id == finite.id))
        row.deadline = await database_now(session) - timedelta(seconds=1)
    with tenant_scoped_scans(database, actor.tenant_id):
        assert await service.dispatchable(kind="AGENT") == []
    assert (await service.get(finite.uid, actor)).status == RunStatus.TIMED_OUT
