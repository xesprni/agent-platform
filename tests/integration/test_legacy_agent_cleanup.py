"""真实MySQL与SDK状态下验证旧开发图清理；仅创建随机隔离租户的合成记录。"""
import asyncio
import json
import sys
from datetime import datetime, timedelta
from typing import TypedDict

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langgraph.graph import END, START, StateGraph
from runtime_fixtures import extension_by_uid
from sqlalchemy import event, func, select
from sqlalchemy.sql.dml import Delete

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.legacy_cleanup import (
    LegacyAgentCleanupService,
    LegacyCleanupEvidence,
    LegacyCleanupScope,
)
from agent_platform.modules.agents.models import (
    AgentMessage,
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
    AgentThreadPurgeTarget,
    AgentToolReceipt,
)
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Change
from agent_platform.modules.history.models import HistoryAnalysisReport
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
EVIDENCE = LegacyCleanupEvidence(backup_sha256="a" * 64, restore_verified=True,
                                 maintenance_confirmed=True)


@pytest.fixture
async def environment():
    settings = Settings()
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"cleanup-test-{new_id()}", username="cleanup", is_admin=True, permissions=frozenset(p.value for p in Permission)))
    yield database, settings, actor
    await database.close()


async def profile(environment, *, version=2):
    database, _, actor = environment
    identifier = new_id()
    async with database.sessions.begin() as session:
        profile_row = AgentProfile(uid=identifier, tenant_id=actor.tenant_id, owner_id=actor.internal_id,
            visibility="private", name="仅清理合成测试", revision=1)
        session.add(profile_row)
        await session.flush()
        session.add(AgentProfileRevision(profile_id=profile_row.id, revision=1, schema_version=version,
            config={"schema_version": version, "prompt": {"protocol_version": 2 if version == 4 else 1}},
            digest="b" * 64, creator_id=actor.internal_id))
    return identifier


async def terminal_thread(environment, profile_id, *, version=2):
    database, _, actor = environment
    thread_id, run_id, checkpoint = new_id(), new_id(), new_id()
    now = utcnow()
    async with database.sessions.begin() as session:
        parent = await session.scalar(select(AgentProfile).where(AgentProfile.uid == profile_id))
        thread_row = AgentThread(uid=thread_id, tenant_id=actor.tenant_id, actor_id=actor.internal_id,
            profile_id=parent.id, profile_revision=1, title="合成会话")
        run_row = Run(uid=run_id, tenant_id=actor.tenant_id, actor_id=actor.internal_id,
            client_id=actor.internal_id, kind="AGENT", mode="CHAT", scenario="cleanup-test", request_id=new_id(),
            input_digest="c" * 64, bundle_digest="d" * 64,
            bundle={"profile_id": profile_id, "config": {"schema_version": version, "prompt": {"protocol_version": 2 if version == 4 else 1}, "memory": {"enabled": True}}},
            inputs={"input": "合成输入"}, status="SUCCEEDED", attempt=1,
            deadline=now + timedelta(seconds=120), as_of_time=now, next_attempt_at=now,
            completed_at=now)
        session.add_all([thread_row, run_row])
        await session.flush()
        session.add(AgentRun(run_id=run_row.id, thread_id=thread_row.id, profile_revision=1,
            request_key=new_id(), input_digest="c" * 64, writer_stopped=True, checkpoint_id=checkpoint))
        session.add(AgentMessage(thread_id=thread_row.id, run_id=run_row.id, role="user", content="仅合成内容"))
    return thread_id, run_id, checkpoint


async def test_latest_mixed_private_and_business_evidence_are_excluded(environment):
    database, _, actor = environment
    old = await profile(environment)
    latest = await profile(environment, version=4)
    mixed = await profile(environment)
    async with database.sessions.begin() as session:
        session.add(AgentProfileRevision(profile_id=await session.scalar(select(AgentProfile.id).where(AgentProfile.uid == mixed)), revision=2, schema_version=4,
            config={"schema_version": 4}, digest="e" * 64, creator_id=actor.internal_id))
    _, run_id, _ = await terminal_thread(environment, old)
    async with database.sessions.begin() as session:
        session.add(AgentToolReceipt(run_id=await session.scalar(select(Run.id).where(Run.uid == run_id)), tool_call_id="business", input_digest="f" * 64,
            result={"change_id": new_id()}))
    service = LegacyAgentCleanupService(database, "source")
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old, latest, mixed],
        reason="仅验证隔离旧开发图清理"), actor)
    assert not manifest.targets
    assert manifest.excluded[old] == "CLEANUP_BUSINESS_REFERENCE"
    assert manifest.excluded[latest] == manifest.excluded[mixed] == "CLEANUP_LATEST_OR_MIXED"
    other = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id, is_admin=True, permissions=actor.permissions))
    hidden = await service.plan(LegacyCleanupScope(profile_ids=[latest], reason="验证私有对象无法旁路"), other)
    assert hidden.excluded[latest] == "AGENT_NOT_FOUND"


async def test_manifest_cas_and_repeated_apply_preserve_latest_and_audit(environment):
    database, _, actor = environment
    old = await profile(environment)
    latest = await profile(environment, version=4)
    service = LegacyAgentCleanupService(database, "source")
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="备份后验证隔离对象删除"), actor)
    assert len(manifest.targets) == 1
    async with database.sessions.begin() as session:
        row = await session.scalar(select(AgentProfile).where(AgentProfile.uid == old))
        row.revision = 2
        session.add(AgentProfileRevision(profile_id=await session.scalar(select(AgentProfile.id).where(AgentProfile.uid == old)), revision=2, schema_version=2,
            config={"schema_version": 2}, digest="e" * 64, creator_id=actor.internal_id))
    with pytest.raises(DomainError) as changed:
        await service.apply(manifest, EVIDENCE, actor)
    assert changed.value.code == "CLEANUP_MANIFEST_CHANGED"
    fresh = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="重新核实并封存合成清单"), actor)
    assert (await service.apply(fresh, EVIDENCE, actor)).completed == [old]
    assert (await service.apply(fresh, EVIDENCE, actor)).completed == [old]
    async with database.sessions() as session:
        assert await session.scalar(select(AgentProfile).where(AgentProfile.uid == old)) is None
        assert await session.scalar(select(AgentProfile).where(AgentProfile.uid == latest)) is not None
        assert await session.get(Identity, actor.internal_id) is not None
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.resource_id == old, AuditRecord.action == "agent.legacy_cleanup.completed")) == 1


class CounterState(TypedDict):
    value: int


async def test_real_sdk_exact_keys_deleted_after_freeze_without_touching_other_namespace(environment):
    database, settings, actor = environment
    old = await profile(environment)
    thread_id, run_id, checkpoint = await terminal_thread(environment, old)
    async with AgentPersistenceFactory(PersistenceOptions(database_url=settings.database_url)) as persistence:
        assert persistence.checkpointer is not None and persistence.store is not None
        builder = StateGraph(CounterState)
        builder.add_node("count", lambda state: {"value": state["value"] + 1})
        builder.add_edge(START, "count")
        builder.add_edge("count", END)
        graph = builder.compile(checkpointer=persistence.checkpointer)
        await graph.ainvoke({"value": 1}, {"configurable": {"thread_id": checkpoint}})
        namespace = ("agent_memory", actor.tenant_id, old, actor.id)
        await persistence.store.aput(namespace, run_id, {"synthetic": True})
        await persistence.store.aput((*namespace, "v4"), run_id, {"synthetic": True})
        await persistence.store.aput(namespace, "untouched", {"synthetic": True})
        service = LegacyAgentCleanupService(database, "source", persistence)
        manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="验证真实SDK定向清理"), actor)
        assert manifest.targets[0].thread_ids == [thread_id]
        await service.apply(manifest, EVIDENCE, actor)
        assert await persistence.checkpointer.aget_tuple({"configurable": {"thread_id": checkpoint}}) is None
        assert await persistence.store.aget(namespace, run_id) is None
        assert await persistence.store.aget((*namespace, "v4"), run_id) is None
        assert await persistence.store.aget(namespace, "untouched") is not None
        await persistence.store.adelete(namespace, "untouched")
    async with database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == run_id)) is None
        assert await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id)) is None


async def test_active_or_unproven_writer_is_excluded_without_modification(environment):
    database, _, actor = environment
    old = await profile(environment)
    thread_id, run_id, _ = await terminal_thread(environment, old)
    async with database.sessions.begin() as session:
        extension = await extension_by_uid(session, run_id)
        extension.writer_stopped = False
    service = LegacyAgentCleanupService(database, "source")
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="验证未知写入者保护"), actor)
    assert manifest.excluded[old] == "CLEANUP_WRITER_UNPROVEN"
    async with database.sessions() as session:
        assert (await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))).purge_state == "ACTIVE"
        assert (await session.scalar(select(AgentProfile).where(AgentProfile.uid == old))).enabled


class InterruptiblePersistence:
    """只模拟SDK部分完成后断线，真实SDK成功路径由上面的用例验证。"""

    def __init__(self):
        self.calls = 0
        self.fail = True

    async def purge_thread_state(self, command):
        self.calls += 1
        if self.fail:
            self.fail = False
            raise ConnectionError("synthetic interruption")


async def test_sdk_interruption_keeps_frozen_graph_and_original_manifest_can_resume(environment):
    database, _, actor = environment
    old = await profile(environment)
    thread_id, run_id, _ = await terminal_thread(environment, old)
    persistence = InterruptiblePersistence()
    service = LegacyAgentCleanupService(database, "source", persistence)
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="验证SDK中断后精确续作"), actor)
    with pytest.raises(ConnectionError):
        await service.apply(manifest, EVIDENCE, actor)
    async with database.sessions() as session:
        assert not (await session.scalar(select(AgentProfile).where(AgentProfile.uid == old))).enabled
        assert (await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))).purge_state == "LEGACY_CLEANUP"
        assert await session.scalar(select(Run).where(Run.uid == run_id)) is not None
    different_batch = manifest.model_copy(update={"cleanup_id": new_id()})
    with pytest.raises(DomainError) as frozen:
        await service.apply(different_batch, EVIDENCE, actor)
    assert frozen.value.code == "CLEANUP_FREEZE_CONFLICT"
    assert (await service.apply(manifest, EVIDENCE, actor)).completed == [old]
    assert persistence.calls == 2


async def test_orm_failure_rolls_back_entire_graph_after_sdk_phase(environment):
    database, _, actor = environment
    old = await profile(environment)
    thread_id, run_id, _ = await terminal_thread(environment, old)
    persistence = InterruptiblePersistence()
    persistence.fail = False
    service = LegacyAgentCleanupService(database, "source", persistence)
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="验证关系图删除的ORM事务回滚"), actor)

    def reject_final_delete(connection, clause, multiparams, params, execution_options):
        if isinstance(clause, Delete) and clause.table.name == "agent_profile":
            raise RuntimeError("synthetic rollback")

    event.listen(database.engine.sync_engine, "before_execute", reject_final_delete)
    try:
        with pytest.raises(RuntimeError):
            await service.apply(manifest, EVIDENCE, actor)
    finally:
        event.remove(database.engine.sync_engine, "before_execute", reject_final_delete)
    async with database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == run_id)) is not None
        assert await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id)) is not None
        assert await session.scalar(select(AgentMessage.id).where(AgentMessage.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery()))
    assert (await service.apply(manifest, EVIDENCE, actor)).completed == [old]


@pytest.mark.parametrize("mutation", ["future", "boolean", "string", "prompt", "revision", "thread_revision", "missing_config"])
async def test_unknown_or_inconsistent_fixed_run_is_excluded(environment, mutation):
    """历史标记不完整或关系断裂时，不能靠Profile仍旧就猜测SDK和删除边界。"""
    database, _, actor = environment
    old = await profile(environment)
    thread_id, run_id, _ = await terminal_thread(environment, old)
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == run_id))
        bundle = dict(row.bundle)
        config = dict(bundle["config"])
        if mutation in {"future", "boolean", "string"}:
            config["schema_version"] = {"future": 5, "boolean": True, "string": "2"}[mutation]
        elif mutation == "prompt":
            config["prompt"] = {"protocol_version": 99}
        elif mutation == "revision":
            (await extension_by_uid(session, run_id)).profile_revision = 99
        elif mutation == "thread_revision":
            (await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))).profile_revision = 99
        bundle["config"] = None if mutation == "missing_config" else config
        row.bundle = bundle
    service = LegacyAgentCleanupService(database, "source")
    manifest = await service.plan(LegacyCleanupScope(profile_ids=[old], reason="核验旧运行协议与固定关系"), actor)
    assert not manifest.targets
    assert manifest.excluded[old] in {"CLEANUP_PROTOCOL_UNKNOWN", "CLEANUP_ORPHAN_GRAPH"}
    async with database.sessions() as session:
        assert (await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))).purge_state == "ACTIVE"
        assert (await session.scalar(select(AgentProfile).where(AgentProfile.uid == old))).enabled


@pytest.mark.parametrize("purging", [True, False])
async def test_existing_purge_or_sdk_target_is_not_discarded(environment, purging):
    database, _, actor = environment
    old = await profile(environment)
    thread_id, _, _ = await terminal_thread(environment, old)
    async with database.sessions.begin() as session:
        if purging:
            (await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))).purge_state = "PURGING"
        else:
            session.add(AgentThreadPurgeTarget(thread_id=await session.scalar(select(AgentThread.id).where(AgentThread.uid == thread_id)), kind="CHECKPOINT", target_key=new_id()))
    manifest = await LegacyAgentCleanupService(database, "source").plan(
        LegacyCleanupScope(profile_ids=[old], reason="保护已冻结的其他清理定位"), actor)
    assert manifest.excluded[old] == "CLEANUP_PURGE_IN_PROGRESS"
    async with database.sessions() as session:
        assert await session.scalar(select(AgentProfile).where(AgentProfile.uid == old)) is not None


async def test_checkpoint_referenced_by_latest_profile_is_preserved(environment):
    database, _, actor = environment
    old, latest = await profile(environment), await profile(environment, version=4)
    _, old_run, shared_checkpoint = await terminal_thread(environment, old)
    _, latest_run, _ = await terminal_thread(environment, latest, version=4)
    async with database.sessions.begin() as session:
        (await extension_by_uid(session, latest_run)).checkpoint_id = shared_checkpoint
    manifest = await LegacyAgentCleanupService(database, "source").plan(
        LegacyCleanupScope(profile_ids=[old], reason="防止跨清单checkpoint共享误删"), actor)
    assert manifest.excluded[old] == "CLEANUP_EXTERNAL_REFERENCE"
    async with database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == old_run)) is not None
        assert await session.scalar(select(Run).where(Run.uid == latest_run)) is not None


@pytest.mark.parametrize("kind", ["report_source", "report_replay", "check_fixed", "check_sample"])
async def test_persisted_json_evidence_reference_prevents_deletion(environment, kind):
    """验证已持久历史引用的保守门禁，不冒充当前报告业务创建流程的验收。"""
    database, _, actor = environment
    old = await profile(environment)
    _, run_id, _ = await terminal_thread(environment, old)
    async with database.sessions.begin() as session:
        policy_row = Policy(tenant_id=actor.tenant_id, name="证据引用", scenario=new_id())
        session.add(policy_row)
        await session.flush()
        if kind.startswith("report"):
            field = "source_run_id" if kind == "report_source" else "replay_run_id"
            session.add(HistoryAnalysisReport(tenant_id=actor.tenant_id, actor_id=actor.internal_id,
                request_key=new_id(), input_digest="a" * 64, policy_id=policy_row.id, report_digest="b" * 64,
                statistics={"evidence": [{field: run_id}]}))
        else:
            evidence = ({"evidence": {"fixed_sample_runs": {"sample": run_id}}}
                if kind == "check_fixed" else {"checks": [{"samples": [{"source_run_id": run_id}]}]})
            session.add(Change(tenant_id=actor.tenant_id, policy_id=policy_row.id, content_digest="a" * 64,
                bundle={}, created_by=actor.internal_id, check_report=evidence))
    manifest = await LegacyAgentCleanupService(database, "source").plan(
        LegacyCleanupScope(profile_ids=[old], reason="保留报告与审核所引用的历史证据"), actor)
    assert manifest.excluded[old] == "CLEANUP_BUSINESS_REFERENCE"
    async with database.sessions() as session:
        assert await session.scalar(select(Run).where(Run.uid == run_id)) is not None


async def test_terminate_old_run_uses_real_dead_process_without_loading_old_config(environment, monkeypatch):
    """真实子进程退出后可终结旧快照；配置Loader不可参与terminate路径。"""
    database, settings, actor = environment
    old = await profile(environment)
    thread_id, run_id, _ = await terminal_thread(environment, old)
    code = """import json,time
from agent_platform.adapters.agent_runtime.process_proof import LocalProcessProof
p=LocalProcessProof().current()
print(json.dumps({'host':p.host,'pid':p.pid,'started':p.process_started_at.isoformat()}),flush=True)
time.sleep(60)
"""
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", code, stdout=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(10):
            identity = json.loads(await process.stdout.readline())
        process.kill()
        await process.wait()
        async with database.sessions.begin() as session:
            thread = await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))
            run = await session.scalar(select(Run).where(Run.uid == run_id))
            thread.active_run_id = run.id
            run.status = "RECOVERY_PENDING"
            extension = await extension_by_uid(session, run_id)
            extension.writer_stopped = False
            extension.worker_host = identity["host"]
            extension.worker_pid = identity["pid"]
            extension.worker_process_started_at = datetime.fromisoformat(identity["started"])
            extension.worker_registered_at = utcnow()
            extension.worker_attempt = 1

        def reject_load(*args, **kwargs):
            raise AssertionError("terminate不应解析旧配置")

        monkeypatch.setattr(AgentConfigLoader, "load", reject_load)
        result = await AgentRecoveryService(database, settings).recover(RecoverAgentCommand(
            run_id=run_id, expected_attempt=1, action="terminate", reason="验证旧协议真实停写终结路径"), actor)
        assert result["status"] == "CANCELLED"
        assert result["proof"] == "PROCESS_ABSENT"
        async with database.sessions() as session:
            assert (await extension_by_uid(session, run_id)).writer_stopped
            thread = await session.scalar(select(AgentThread).where(AgentThread.uid == thread_id))
            assert thread.active_run_id is None and thread.checkpoint_generation == 1
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
