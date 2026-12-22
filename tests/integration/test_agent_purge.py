"""真实 MySQL Saver/Store 协调清理：冻结、幂等重试、去重、隔离和业务证据保留。"""
import asyncio

import httpx
import pytest
from runtime_fixtures import extension_by_uid
from sqlalchemy import func, select
from test_agent_worker import ScriptedModel, start

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.modules.agents.models import (
    AgentEvent,
    AgentMessage,
    AgentRun,
    AgentThread,
    AgentThreadPurgeTarget,
    AgentToolReceipt,
)
from agent_platform.modules.agents.purge import (
    AgentThreadPurgeService,
    PurgeState,
    PurgeThreadCommand,
)
from agent_platform.modules.agents.purge_worker import AgentThreadPurgeWorker, PurgeWorkerOptions
from agent_platform.modules.agents.schemas import (
    CreateThreadCommand,
    SendMessageCommand,
    ThreadListQuery,
)
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)
COMMAND = PurgeThreadCommand(confirmed=True, reason="仅清理合成测试会话，保留业务审计")


async def complete(environment, accepted, *, action=""):
    database, settings, runtime, persistence, _ = environment
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action=action)).execute(accepted["id"])
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert row.status == "SUCCEEDED", row.error
        extension = await session.get(AgentRun, row.id)
        return extension.checkpoint_id


async def drain(worker, service, thread_id, actor):
    for _ in range(100):
        current = await service.status(thread_id, actor)
        if current["state"] == PurgeState.PURGED:
            return current
        assert await worker.process(thread_id)
    pytest.fail("有限测试数据的清理未能收敛")


async def test_purge_deduplicates_checkpoint_deletes_store_and_keeps_other_thread_and_business_evidence(environment):
    database, _, _, persistence, actor = environment
    conversations, thread, first = await start(environment, tools=["rules.list"], cross_thread=True)
    checkpoint = await complete(environment, first, action="rules_list")
    second = await conversations.send(thread["id"], SendMessageCommand(content="同会话第二轮", idempotency_key="second"), actor)
    assert await complete(environment, second) == checkpoint
    other = await conversations.create(CreateThreadCommand(profile_id=thread["profile_id"]), actor)
    other_run = await conversations.send(other["id"], SendMessageCommand(content="必须保留的另一会话", idempotency_key="other"), actor)
    other_checkpoint = await complete(environment, other_run)
    namespace = ("agent_memory", actor.tenant_id, thread["profile_id"], actor.id, "v4")
    assert await persistence.store.aget(namespace, first["id"]) is not None
    # 只补本测试精确key的历史Store事实，清理仍覆盖旧namespace，不恢复旧执行图。
    legacy_namespace = namespace[:-1]
    for accepted in (first, second, other_run):
        await persistence.store.aput(legacy_namespace, accepted["id"], {"legacy": True})
    service = AgentThreadPurgeService(database)
    assert (await service.request(thread["id"], COMMAND, actor))["state"] == "PURGING"
    worker = AgentThreadPurgeWorker(database, persistence, PurgeWorkerOptions(discovery_batch_size=1,
        sdk_batch_size=1, projection_batch_size=1))
    for _ in range(3):
        assert await worker.process(thread["id"])
    async with database.sessions() as session:
        targets = (await session.scalars(select(AgentThreadPurgeTarget).where(AgentThreadPurgeTarget.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery()))).all()
        assert sum(item.kind == "CHECKPOINT" for item in targets) == 1
        assert sum(item.kind == "MEMORY" for item in targets) == 2
    result = await drain(worker, service, thread["id"], actor)
    assert result["phase"] == "DONE" and result["retains_business_evidence"] is True
    assert await persistence.checkpointer.aget_tuple({"configurable": {"thread_id": checkpoint}}) is None
    assert await persistence.checkpointer.aget_tuple({"configurable": {"thread_id": other_checkpoint}}) is not None
    assert await persistence.store.aget(namespace, first["id"]) is None
    assert await persistence.store.aget(namespace, second["id"]) is None
    assert await persistence.store.aget(namespace, other_run["id"]) is not None
    assert await persistence.store.aget(legacy_namespace, first["id"]) is None
    assert await persistence.store.aget(legacy_namespace, second["id"]) is None
    assert await persistence.store.aget(legacy_namespace, other_run["id"]) is not None
    async with database.sessions() as session:
        purged_thread_id = select(AgentThread.id).where(
            AgentThread.uid == thread["id"], AgentThread.tenant_id == actor.tenant_id
        ).scalar_subquery()
        purged_run_ids = select(Run.id).where(
            Run.uid.in_([first["id"], second["id"]]), Run.tenant_id == actor.tenant_id
        )
        first_run_id = select(Run.id).where(
            Run.uid == first["id"], Run.tenant_id == actor.tenant_id
        ).scalar_subquery()
        other_run_id = select(Run.id).where(
            Run.uid == other_run["id"], Run.tenant_id == actor.tenant_id
        ).scalar_subquery()
        assert await session.scalar(select(func.count()).select_from(AgentMessage).where(AgentMessage.thread_id == purged_thread_id)) == 0
        # UUID只比较Run.uid；事件外键必须使用同租户解析得到的数字键。
        assert await session.scalar(select(func.count()).select_from(AgentEvent).where(AgentEvent.run_id.in_(purged_run_ids))) == 0
        assert await session.scalar(select(func.count()).select_from(AgentEvent).where(AgentEvent.run_id == other_run_id)) > 0
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(AgentToolReceipt.run_id == first_run_id)) == 1
        retained = await session.scalar(select(Run).where(Run.uid == first["id"], Run.tenant_id == actor.tenant_id))
        assert retained.status == "SUCCEEDED" and retained.inputs["input"] == "第一轮"
        audits = (await session.scalars(select(AuditRecord).where(AuditRecord.resource_id == thread["id"], AuditRecord.tenant_id == actor.tenant_id))).all()
        assert {item.action for item in audits} == {"agent.thread.purge_requested", "agent.thread.purged"}
    assert (await service.request(thread["id"], COMMAND, actor))["state"] == "PURGED"
    assert all(item["id"] != thread["id"] for item in (await conversations.list(ThreadListQuery(limit=100), actor))["items"])
    for operation in (conversations.messages(thread["id"], actor, 0, 10), conversations.get_run(first["id"], actor)):
        with pytest.raises(DomainError) as deleted:
            await operation
        assert deleted.value.code == "THREAD_PURGED"


@pytest.mark.parametrize("memory", [True, False])
async def test_legacy_generation_zero_checkpoint_is_removed_without_persisted_key(environment, memory):
    database, _, _, persistence, actor = environment
    _, thread, accepted = await start(environment, memory=memory)
    checkpoint = await complete(environment, accepted)
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension is not None
        extension.checkpoint_id = None
    service = AgentThreadPurgeService(database)
    await service.request(thread["id"], COMMAND, actor)
    await drain(AgentThreadPurgeWorker(database, persistence), service, thread["id"], actor)
    assert await persistence.checkpointer.aget_tuple({"configurable": {"thread_id": checkpoint}}) is None


async def test_partial_sdk_failure_is_frozen_retryable_and_single_claim_does_not_hold_database_lock(environment, monkeypatch):
    database, _, _, persistence, actor = environment
    conversations, thread, accepted = await start(environment, cross_thread=True)
    await complete(environment, accepted)
    service = AgentThreadPurgeService(database)
    await service.request(thread["id"], COMMAND, actor)
    options = PurgeWorkerOptions(retry_delay_seconds=1)
    worker = AgentThreadPurgeWorker(database, persistence, options)
    assert await worker.process(thread["id"])
    original = persistence.purge_thread_state
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def partial_failure(command):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
        await original(command)
        if calls == 1:
            raise OSError("不应泄漏的连接细节")

    monkeypatch.setattr(persistence, "purge_thread_state", partial_failure)
    running = asyncio.create_task(worker.process(thread["id"]))
    await asyncio.wait_for(entered.wait(), timeout=3)
    assert await asyncio.wait_for(AgentThreadPurgeWorker(database, persistence).process(thread["id"]), timeout=1) is False
    with pytest.raises(DomainError) as frozen:
        await asyncio.wait_for(conversations.send(thread["id"], SendMessageCommand(content="不得写入", idempotency_key="frozen"), actor), timeout=1)
    assert frozen.value.code == "THREAD_PURGING"
    release.set()
    await running
    status = await service.status(thread["id"], actor)
    assert status["state"] == "PURGING" and status["phase"] == "EXTERNAL" and status["error_code"] == "THREAD_PURGE_FAILED"
    assert "不应泄漏" not in str(status)
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentThreadPurgeTarget).where(AgentThreadPurgeTarget.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery())) > 0
        assert await session.scalar(select(func.count()).select_from(AgentMessage).where(AgentMessage.thread_id == select(AgentThread.id).where(AgentThread.uid == thread["id"]).scalar_subquery())) > 0
    await asyncio.sleep(1.05)
    # 新 Worker 实例完全依靠持久阶段和清单续作，模拟控制进程重启。
    await drain(AgentThreadPurgeWorker(database, persistence, options), service, thread["id"], actor)
    assert calls == 2


async def test_purge_refuses_other_owner_tenant_active_and_unknown_writer(environment):
    database, _, _, _, actor = environment
    _, thread, accepted = await start(environment)
    service = AgentThreadPurgeService(database)
    for other in (actor.model_copy(update={"tenant_id": "other"}), actor.model_copy(update={"id": "other", "internal_id": -1})):
        with pytest.raises(DomainError) as scope:
            await service.request(thread["id"], COMMAND, other)
        assert scope.value.code == "THREAD_NOT_FOUND"
    with pytest.raises(DomainError) as active:
        await service.request(thread["id"], COMMAND, actor)
    assert active.value.code == "THREAD_BUSY"
    await complete(environment, accepted)
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, accepted["id"])
        assert extension is not None
        extension.writer_stopped = False
    with pytest.raises(DomainError) as unknown:
        await service.request(thread["id"], COMMAND, actor)
    assert unknown.value.code == "WRITER_NOT_STOPPED"
    async with database.sessions() as session:
        assert (await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))).purge_state == "ACTIVE"


async def test_purge_api_requires_confirmation_and_reports_persistent_state(environment):
    database, settings, _, persistence, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = f"/admin/riskcenter/agent-threads/{thread['id']}/purge"
        assert (await client.post(path, json={"confirmed": False, "reason": COMMAND.reason})).status_code == 422
        response = await client.post(path, json=COMMAND.model_dump())
        assert response.status_code == 202 and response.json()["state"] == "PURGING"
        assert (await client.get(f"/admin/riskcenter/agent-threads/{thread['id']}/messages")).status_code == 410
        service = AgentThreadPurgeService(database)
        await drain(AgentThreadPurgeWorker(database, persistence), service, thread["id"], actor)
        status = await client.get(path)
        assert status.status_code == 200 and status.json()["state"] == "PURGED"


async def test_sdk_timeout_and_abandoned_cleanup_claim_can_resume_without_advancing_stale_cursor(environment, monkeypatch):
    database, _, _, persistence, actor = environment
    _, thread, accepted = await start(environment)
    await complete(environment, accepted)
    service = AgentThreadPurgeService(database)
    await service.request(thread["id"], COMMAND, actor)
    worker = AgentThreadPurgeWorker(database, persistence, PurgeWorkerOptions(io_timeout_seconds=0.1, retry_delay_seconds=1))
    await worker.process(thread["id"])
    original = persistence.purge_thread_state

    async def slow(command):
        await asyncio.sleep(5)
        await original(command)

    monkeypatch.setattr(persistence, "purge_thread_state", slow)
    assert await worker.process(thread["id"])
    assert (await service.status(thread["id"], actor))["error_code"] == "THREAD_PURGE_FAILED"
    monkeypatch.setattr(persistence, "purge_thread_state", original)
    await asyncio.sleep(1.05)
    async with database.sessions() as session:
        internal_thread_id = await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread["id"]))
    abandoned = await worker._claim(internal_thread_id)
    assert abandoned is not None
    # 清理步骤只删除已冻结的不可变目标，失联 lease 到期允许重复删除；不是 Agent 写入者接管。
    from datetime import timedelta

    from agent_platform.bootstrap.database import database_now
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentThread).where(AgentThread.uid == thread["id"]))
        row.purge_lease_until = await database_now(session) - timedelta(seconds=1)
    replacement = AgentThreadPurgeWorker(database, persistence)
    assert await replacement.process(thread["id"])
    async with database.sessions.begin() as session:
        with pytest.raises(DomainError) as stale:
            await worker._owned(session, abandoned)
        assert stale.value.code == "STALE_PURGE_CLAIM"
    await drain(replacement, service, thread["id"], actor)
