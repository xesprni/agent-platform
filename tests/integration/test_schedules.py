"""真实 MySQL 的计划原子触发、重叠、漏轮、撤权与扫描游标恢复。"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from scoped_sessions import tenant_scoped_scans
from sqlalchemy import func, select, update

from agent_platform.adapters.connectors import ConnectorRegistry, ConnectorResult
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.models import PolicyVersion
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.replay import ReplayService
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.models import Schedule
from agent_platform.modules.schedules.scan import DataScanRunner
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    UpdateScheduleCommand,
)
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def scheduled():
    settings = Settings()
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id=f"schedule-{new_id()}", username="schedule-test", permissions=frozenset(permission.value for permission in Permission)))
    async with database.sessions() as session:
        service = RuleService(session, settings)
        policy = await service.create_policy(
            CreatePolicyCommand(name="调度测试", scenario=new_id()), actor
        )
        change = await service.create(
            policy.uid,
            CreateChangeCommand(
                bundle={
                    "schema_version": 2,
                    "graph": {
                        "nodes": [
                            {
                                "id": "feature",
                                "kind": "aggregate",
                                "config": {"expressions": {"score": "42"}},
                            },
                            {
                                "id": "result",
                                "kind": "output",
                                "bindings": {"score": "nodes.feature.score"},
                            },
                        ]
                    }
                }
            ),
            actor,
        )
        revision = RevisionCommand(expected_revision=1)
        await service.check(change.uid, revision, actor)
        await service.submit_review(change.uid, revision, actor)
        await service.approve(change.uid, revision, actor)
        await service.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
    yield database, settings, actor, policy
    async with database.sessions.begin() as session:
        await session.execute(
            update(Schedule).where(Schedule.tenant_id == actor.tenant_id).values(enabled=False)
        )
    await database.close()


@pytest.fixture
async def isolated_schedule_scans(scheduled):
    """调度/控制扫描只见本项租户，其他权限测试仍使用原始Session。"""
    database, _, actor, _ = scheduled
    with tenant_scoped_scans(database, actor.tenant_id):
        yield scheduled


def definition(policy_id: str) -> CreateScheduleCommand:
    return CreateScheduleCommand(
        name="每分钟评估",
        target_kind="RULE_EVALUATION",
        schedule_type="interval",
        interval_seconds=60,
        parameters={"business_id": "validation-business", "policy_id": policy_id},
        timeout_seconds=300,
        max_attempts=2,
    )


async def test_concurrent_tick_misfire_overlap_and_service_identity(isolated_schedule_scans) -> None:
    scheduled = isolated_schedule_scans
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    created = await service.create(definition(policy.uid), actor)
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Schedule).where(Schedule.uid == created["id"]))
        row.next_run_at = utcnow() - timedelta(seconds=185)
        identity = await session.get(Identity, row.service_identity_id)
        assert identity.kind == "service"
        assert Permission.PUBLISH not in identity.permissions
        assert Permission.REVIEW not in identity.permissions
    await asyncio.gather(service.tick(), service.tick())
    history = await service.history(str(created["id"]), actor)
    statuses = [row["status"] for row in history["items"]]
    assert statuses.count("ACCEPTED") == 1
    assert statuses.count("SKIPPED_MISFIRE") == 1
    accepted = next(row for row in history["items"] if row["status"] == "ACCEPTED")
    run = await RunService(database, settings).get(accepted["run_id"], actor)
    assert run.policy_id == policy.id and run.policy_version == 1 and run.max_attempts == 2
    assert (await service.get(str(created["id"]), actor))["service_identity_id"] == created["service_identity_id"]
    overlap = await service.trigger(
        str(created["id"]), ManualTriggerCommand(idempotency_key="overlap"), actor
    )
    assert overlap["status"] == "SKIPPED_OVERLAP"
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(run.uid)
        finished = await RunService(database, settings).get(run.uid, actor)
        assert finished.status == RunStatus.SUCCEEDED and finished.result == {"score": 42}
    finally:
        await runtime.close()


async def test_manual_idempotency_cas_pause_and_revocation(scheduled) -> None:
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    created = await service.create(definition(policy.uid), actor)
    schedule_id = str(created["id"])
    command = ManualTriggerCommand(idempotency_key="same")
    results = await asyncio.gather(
        service.trigger(schedule_id, command, actor), service.trigger(schedule_id, command, actor)
    )
    assert results[0]["id"] == results[1]["id"]
    with pytest.raises(DomainError) as caught:
        await service.trigger(
            schedule_id, ManualTriggerCommand(idempotency_key="same", reason="different"), actor
        )
    assert caught.value.code == "IDEMPOTENCY_CONFLICT"
    await service.set_enabled(schedule_id, False, actor)
    with pytest.raises(DomainError) as caught:
        await service.update(
            schedule_id, UpdateScheduleCommand(expected_revision=1, name="stale"), actor
        )
    assert caught.value.code == "REVISION_CONFLICT"
    await RunService(database, settings).cancel(str(results[0]["run_id"]), actor)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.uid == created["service_identity_id"])
            .values(enabled=False)
        )
    blocked = await service.trigger(
        schedule_id, ManualTriggerCommand(idempotency_key="revoked"), actor
    )
    assert blocked["status"] == "BLOCKED"
    assert blocked["details"]["error"]["code"] == "SCHEDULE_IDENTITY_DISABLED"


async def test_create_retry_shares_identity_and_checks_original_definition(scheduled) -> None:
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    command = definition(policy.uid).model_copy(update={"idempotency_key": new_id()})
    first, repeated = await asyncio.gather(
        service.create(command, actor), service.create(command, actor)
    )
    assert first == repeated
    assert "idempotency_key" not in first
    async with database.sessions() as session:
        for model, predicate in (
            (Schedule, Schedule.tenant_id == actor.tenant_id),
            (Identity, (Identity.tenant_id == actor.tenant_id) & (Identity.kind == "service")),
            (
                AuditRecord,
                (AuditRecord.resource_id == first["id"])
                & (AuditRecord.action == "schedule.create"),
            ),
        ):
            assert (
                await session.scalar(select(func.count()).select_from(model).where(predicate)) == 1
            )

    edited = await service.update(
        str(first["id"]), UpdateScheduleCommand(expected_revision=1, name="新名称"), actor
    )
    assert await service.create(command, actor) == edited
    with pytest.raises(DomainError) as conflict:
        await service.create(command.model_copy(update={"name": "不同请求"}), actor)
    assert (conflict.value.code, conflict.value.status_code) == ("IDEMPOTENCY_CONFLICT", 409)
    other = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="other-schedule-creator",
            permissions=actor.permissions,
        ),
    )
    assert (await service.create(command, other))["id"] != first["id"]


async def test_candidate_schedule_replay_persists_exact_evidence_revision(scheduled) -> None:
    database, settings, actor, policy = scheduled
    async with database.sessions() as session:
        version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        candidate = await RuleService(session, settings).create(
            policy.uid, CreateChangeCommand(bundle=version.bundle, base_version=1), actor
        )
    runs = RunService(database, settings)
    source = await runs.submit_generic(
        GenericRunCommand(
            business_id="schedule-replay",
            kind="SIMULATION",
            request_id=new_id(),
            scenario="schedule-replay",
            policy_id=policy.uid,
            snapshot=version.bundle,
            payload={},
        ),
        actor,
    )
    await runs.cancel(source.uid, actor)
    service = ScheduleService(database, settings)
    schedule = await service.create(
        CreateScheduleCommand(
            name="候选回放",
            target_kind="REPLAY",
            schedule_type="interval",
            interval_seconds=60,
            parameters={"source_run_id": source.uid, "candidate_change_id": candidate.uid},
        ),
        actor,
    )
    trigger = await service.trigger(
        str(schedule["id"]), ManualTriggerCommand(idempotency_key=new_id()), actor
    )
    assert trigger["status"] == "ACCEPTED", trigger
    replay = await runs.get(str(trigger["run_id"]), actor)
    assert (replay.candidate_change_id, replay.candidate_revision) == (
        candidate.id,
        candidate.revision,
    )
    assert replay.bundle_digest == candidate.content_digest
    report = await ReplayService(database, settings).report(replay.uid, actor)
    assert (report["candidate_change_id"], report["candidate_revision"]) == (
        candidate.uid,
        candidate.revision,
    )


async def test_resume_rejects_fixed_old_policy_without_changing_enabled_or_revision(scheduled):
    """当前计划退役后不能经恢复开关重新启用固定旧格式。"""
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    spec = definition(policy.uid).model_copy(update={"enabled": False, "version_mode": "fixed"})
    spec.parameters.policy_version = 1
    created = await service.create(spec, actor)
    async with database.sessions.begin() as session:
        old = await session.scalar(select(PolicyVersion).where(PolicyVersion.policy_id == policy.id))
        old.bundle = {**old.bundle, "schema_version": 1}
    with pytest.raises(DomainError) as rejected:
        await service.set_enabled(str(created["id"]), True, actor)
    assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    async with database.sessions() as session:
        row = await session.scalar(select(Schedule).where(Schedule.uid == created["id"]))
        assert row.enabled is False and row.revision == 1


@pytest.mark.parametrize("private_mode", ["AGENT_SIMULATION", "AGENT_REPLAY"])
async def test_schedule_cannot_publish_private_agent_source_via_replay(
    scheduled, private_mode: str
) -> None:
    """配置时和旧计划实际触发时均拒绝私有来源，不继承人类会话所有权。"""
    database, settings, actor, policy = scheduled
    runs = RunService(database, settings)
    source = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            mode="SIMULATION",
            request_id=new_id(),
            scenario="schedule-replay-scope",
            policy_id=policy.uid,
            snapshot={"schema_version": 2},
            payload={},
        ),
        actor,
    )
    await runs.cancel(source.uid, actor)
    command = CreateScheduleCommand(
        name="回放来源边界",
        target_kind="REPLAY",
        schedule_type="interval",
        interval_seconds=60,
        parameters={"source_run_id": source.uid},
    )
    service = ScheduleService(database, settings)
    existing = await service.create(command, actor)
    async with database.sessions.begin() as session:
        # 构造旧版本已保存的计划，验证执行时同样重验，不能只拦截新表单。
        await session.execute(update(Run).where(Run.id == source.id).values(mode=private_mode))
    with pytest.raises(DomainError) as caught:
        await service.create(command, actor)
    assert caught.value.code == "REPLAY_SOURCE_UNAVAILABLE"
    blocked = await service.trigger(
        str(existing["id"]), ManualTriggerCommand(idempotency_key="private-source"), actor
    )
    assert blocked["status"] == "BLOCKED"
    assert blocked["run_id"] is None
    assert blocked["details"]["error"]["code"] == "REPLAY_SOURCE_UNAVAILABLE"


async def test_data_scan_crash_reuses_accepted_events_and_advances_after_batch(scheduled) -> None:
    from agent_platform.modules.connections.schemas import CreateConnectionCommand
    from agent_platform.modules.connections.service import ConnectionService

    database, settings, actor, policy = scheduled
    async with database.sessions() as session:
        source = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name=new_id(), kind="http", config={"base_url": "https://scan.test"}
            ),
            actor,
        )
    service = ScheduleService(database, settings)
    spec = definition(policy.uid).model_dump(mode="json")
    spec.update(
        target_kind="DATA_SCAN",
        parameters={
            "policy_id": policy.uid,
            "scan": {
                "connection_id": source["id"],
                "connection_revision": 1,
                "operation": {"connection_ref": source["id"], "path": "/events"},
                "initial_cursor": {"event_time": "2026-01-01T00:00:00Z", "event_id": ""},
                "source_consistency": "append_only",
                "batch_size": 2,
                "max_batches": 2,
            },
        },
    )
    schedule = await service.create(CreateScheduleCommand.model_validate(spec), actor)
    triggered = await service.trigger(
        str(schedule["id"]),
        ManualTriggerCommand(
            idempotency_key="scan",
            window_start=datetime(2026, 1, 1, tzinfo=UTC),
            window_end=datetime(2026, 1, 2, tzinfo=UTC),
        ),
        actor,
    )
    runs = RunService(database, settings)
    claim = await runs.claim(str(triggered["run_id"]), kind="SCHEDULE")
    assert claim is not None

    class Source:
        calls = 0

        async def fetch(self, request, context):
            self.calls += 1
            if request.parameters["cursor_event_id"] == "b":
                return ConnectorResult(value={"rows": []})
            return ConnectorResult(
                value={
                    "rows": [
                        {
                            "business_id": "validation-business",
                            "event_id": "a",
                            "event_time": "2026-01-01T01:00:00Z",
                            "subject_id": "one",
                            "data": {"amount": 1},
                        },
                        {
                            "business_id": "validation-business",
                            "event_id": "b",
                            "event_time": "2026-01-01T01:00:00Z",
                            "subject_id": "two",
                            "data": {"amount": 2},
                        },
                    ]
                }
            )

    source_adapter = Source()
    runner = DataScanRunner(database, settings, ConnectorRegistry({"http": source_adapter}))
    original_accept = runner.runs.accept_generic
    accepted = 0

    async def fail_second(session, command, run_actor, *, origin=None):
        nonlocal accepted
        accepted += 1
        if accepted == 2:
            raise DomainError("INJECTED_FAILURE", "第二条接受前故障")
        return await original_accept(session, command, run_actor, origin=origin)

    runner.runs.accept_generic = fail_second
    with pytest.raises(DomainError, match="故障"):
        await runner.evaluate(claim)
    async with database.sessions() as session:
        row = await session.scalar(select(Schedule).where(Schedule.uid == schedule["id"]))
        assert row.scan_cursor["event_id"] == ""
    runner.runs.accept_generic = original_accept
    result = await runner.evaluate(claim)
    assert result["cursor"]["event_id"] == "b"
    async with database.sessions() as session:
        events = (
            await session.scalars(
                select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "DATA_SCAN_EVENT")
            )
        ).all()
        assert len(events) == 2
    assert source_adapter.calls == 2  # 重试第一页使用持久快照，第二次外查是空尾页。


async def test_real_redis_celery_duplicate_delivery_and_failed_dispatch(
    isolated_schedule_scans, monkeypatch, tmp_path
) -> None:
    """专用队列实际启动 prefork 子进程，失败投递仍由 MySQL 补发。"""
    import signal
    import subprocess
    import time
    from pathlib import Path

    from agent_platform.entrypoints.worker import celery_app
    from agent_platform.modules.runs.models import RunAttempt

    database, settings, actor, policy = isolated_schedule_scans
    service = ScheduleService(database, settings)
    schedule = await service.create(definition(policy.uid), actor)
    trigger = await service.trigger(
        str(schedule["id"]), ManualTriggerCommand(idempotency_key="celery"), actor
    )
    run_id = str(trigger["run_id"])
    queue = f"schedule-test-{new_id()}"
    runtime = Runtime(database, settings)

    class TestProcess:
        # 本例聚焦 broker 故障；TTL 的真实 Store 清理由独立用例验证。
        memory_cleanup_next_at = float("inf")
        # 队列采样由 control_metrics/dispatch 专项覆盖，不改变本例真实派发断言。
        queue_sample_next_at = float("inf")

        async def resources(self):
            return database, runtime

    process = TestProcess()
    process.settings = settings
    monkeypatch.setattr(celery_app, "process", lambda: process)
    original_send = celery_app.app.send_task
    failed = False

    def broken_send(name, args, queue, **options):
        nonlocal failed
        if args == [run_id]:
            failed = True
            raise ConnectionError("测试投递失败")
        return original_send(name, args=args, queue=queue)

    monkeypatch.setattr(celery_app.app, "send_task", broken_send)
    await celery_app._control_tick()
    assert failed
    pending = await RunService(database, settings).get(run_id, actor)
    assert pending.status == RunStatus.QUEUED and pending.last_dispatch_at is not None
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.uid == run_id)
            .values(last_dispatch_at=utcnow() - timedelta(seconds=60))
        )

    def routed_send(name, args, queue, **options):
        return original_send(name, args=args, queue=test_queue if args == [run_id] else queue)

    test_queue = queue
    monkeypatch.setattr(celery_app.app, "send_task", routed_send)
    log_path = tmp_path / "celery.log"
    with log_path.open("wb") as log:
        child = await asyncio.to_thread(
            subprocess.Popen,
            [
                str(Path(".venv/bin/celery")),
                "-A",
                "agent_platform.entrypoints.worker.celery_app:app",
                "worker",
                "--pool=prefork",
                "--concurrency=2",
                "-Q",
                queue,
                f"--hostname={queue}@%h",
                "--loglevel=WARNING",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            await celery_app._control_tick()
            await asyncio.to_thread(original_send, "agent_platform.rule", args=[run_id], queue=queue)
            until = time.monotonic() + 30
            while time.monotonic() < until:
                result = await RunService(database, settings).get(run_id, actor)
                if result.status == RunStatus.SUCCEEDED:
                    break
                if child.poll() is not None:
                    pytest.fail(log_path.read_text())
                await asyncio.sleep(0.2)
            else:
                pytest.fail(
                    f"Celery运行未成功：{result.status} {result.error}\n{log_path.read_text()}"
                )
            assert result.result == {"score": 42}
            async with database.sessions() as session:
                attempts = (
                    await session.scalars(select(RunAttempt).where(RunAttempt.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery()))
                ).all()
                assert len(attempts) == 1
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    await asyncio.to_thread(child.wait, timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    await asyncio.to_thread(child.wait, timeout=5)
            await runtime.close()


async def test_data_scan_real_mysql_source_json_column_and_fixed_policy(scheduled) -> None:
    from sqlalchemy.engine import make_url

    from agent_platform.modules.connections.schemas import CreateConnectionCommand
    from agent_platform.modules.connections.service import ConnectionService

    database, settings, actor, policy = scheduled
    # 此用例的外部数据源始终为 MySQL，应用库可为 SQL Server。
    address = make_url(settings.database_url)
    if address.get_backend_name() == "mssql":
        address = make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"])
        assert address.drivername == "mysql+asyncmy" and address.database
    async with database.sessions() as session:
        source = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name=new_id(),
                kind="sql",
                config={
                    "host": address.host,
                    "port": address.port,
                    "database": address.database,
                    "tls": False,
                },
                credential={"username": address.username, "password": address.password},
            ),
            actor,
        )
    spec = definition(policy.uid).model_dump(mode="json")
    spec.update(
        target_kind="DATA_SCAN",
        parameters={
            "policy_id": policy.uid,
            "scan": {
                "connection_id": source["id"],
                "connection_revision": 1,
                "source_consistency": "append_only",
                "operation": {
                    "connection_ref": source["id"],
                    "query": "SELECT 'event-1' AS event_id, 'validation-business' AS business_id, :window_end AS event_time, 'subject-1' AS subject_id, JSON_OBJECT('amount', 9) AS data WHERE :cursor_event_id = '' AND :cursor_event_time < :window_end",
                },
                "initial_cursor": {"event_time": "2026-01-01T00:00:00Z", "event_id": ""},
                "batch_size": 2,
            },
        },
    )
    service = ScheduleService(database, settings)
    schedule = await service.create(CreateScheduleCommand.model_validate(spec), actor)
    trigger = await service.trigger(
        str(schedule["id"]),
        ManualTriggerCommand(
            idempotency_key="scan-sql",
            window_start=datetime(2026, 1, 1, tzinfo=UTC),
            window_end=datetime(2026, 1, 2, tzinfo=UTC),
        ),
        actor,
    )
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(
            str(trigger["run_id"]), "SCHEDULE"
        )
        run = await RunService(database, settings).get(str(trigger["run_id"]), actor)
        assert run.status == RunStatus.SUCCEEDED, run.error
        assert run.result["cursor"]["event_id"] == "event-1"
        async with database.sessions() as session:
            event_run = await session.scalar(
                select(Run).where(Run.tenant_id == actor.tenant_id, Run.mode == "DATA_SCAN_EVENT")
            )
            assert event_run.inputs["data"] == {"amount": 9}
            assert event_run.policy_version == 1
        await WorkerExecutor(database, settings, runtime).execute(event_run.uid)
        result = await RunService(database, settings).get(event_run.uid, actor)
        assert result.status == RunStatus.SUCCEEDED
    finally:
        await runtime.close()


async def test_prefork_process_kill_lease_takeover_and_snapshot_fencing(
    isolated_schedule_scans, tmp_path
) -> None:
    """真实 HTTP 阻塞取数时强杀整个测试进程组，补投后新 attempt 才能写快照。"""
    import json
    import signal
    import subprocess
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from agent_platform.entrypoints.worker.celery_app import app
    from agent_platform.modules.connections.schemas import CreateConnectionCommand
    from agent_platform.modules.connections.service import ConnectionService
    from agent_platform.modules.runs.models import RunAttempt, RunSnapshot

    database, settings, actor, _ = isolated_schedule_scans
    entered = threading.Event()
    release = threading.Event()
    counter_lock = threading.Lock()
    calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal calls
            with counter_lock:
                calls += 1
                first = calls == 1
            if first:
                entered.set()
                release.wait(timeout=20)
            body = json.dumps({"count": 9, "event_time": "2026-10-23T00:00:00Z", "available_at": "2026-10-23T00:00:00Z", "watermark": "2026-10-23T00:00:00Z"}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    from isolated_callback import callback_host

    host = callback_host()
    server = await asyncio.to_thread(ThreadingHTTPServer, (host, 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    processes: list[subprocess.Popen] = []
    logs = []
    try:
        async with database.sessions() as session:
            connections = ConnectionService(session, settings)
            source = await connections.create(
                CreateConnectionCommand(
                    name=new_id(),
                    kind="http",
                    config={
                        "base_url": f"http://{host}:{server.server_port}",
                        "read_timeout_seconds": 30,
                    },
                ),
                actor,
            )
            snapshot = await connections.snapshot(source["id"], 1, actor)
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="强杀测试", scenario=new_id()), actor
            )
            change = await rules.create(
                policy.uid,
                CreateChangeCommand(
                    bundle={
                        "schema_version": 2,
                        "graph": {
                            "nodes": [
                                {
                                    "id": "data",
                                    "kind": "data",
                                    "config": {"operation_ref": "lookup"},
                                },
                                {
                                    "id": "result",
                                    "kind": "output",
                                    "bindings": {"count": "nodes.data.count"},
                                    "config": {"input_schema": {"type": "object", "properties": {"count": {"type": "integer", "x-feature-unit": "count"}}}},
                                },
                            ]
                        },
                        "connections": {"source": snapshot.model_dump(mode="json")},
                        "operations": {
                            "lookup": {
                                "connection_ref": "source",
                                "path": "/data",
                                "timeout_seconds": 30,
                                "outputs": {"count": "count"},
                                "features": {"count": {
                                    "value_schema": {"type": "integer"}, "unit": "count",
                                    "window": {"kind": "none"}, "missing": "fail",
                                    "freshness": {"kind": "bounded", "max_age_seconds": 31536000},
                                    "temporal": {"kind": "source", "event_time_path": "event_time",
                                                 "available_at_path": "available_at", "watermark_path": "watermark"},
                                }},
                            }
                        },
                    }
                ),
                actor,
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(change.uid, revision, actor)
            await rules.submit_review(change.uid, revision, actor)
            await rules.approve(change.uid, revision, actor)
            await rules.publish(change.uid, PublishCommand(idempotency_key=new_id()), actor)
        service = ScheduleService(database, settings)
        schedule = await service.create(definition(policy.uid), actor)
        trigger = await service.trigger(
            str(schedule["id"]), ManualTriggerCommand(idempotency_key="kill"), actor
        )
        run_id = str(trigger["run_id"])
        queue = f"kill-test-{new_id()}"
        environment = {**os.environ, "AGENT_PLATFORM_RUN_LEASE_SECONDS": "2"}

        async def start_worker(number: int):
            log = (tmp_path / f"kill-worker-{number}.log").open("wb")
            logs.append(log)
            child = await asyncio.to_thread(
                subprocess.Popen,
                [
                    ".venv/bin/celery",
                    "-A",
                    "agent_platform.entrypoints.worker.celery_app:app",
                    "worker",
                    "--pool=prefork",
                    "--concurrency=1",
                    "-Q",
                    queue,
                    f"--hostname={queue}-{number}@%h",
                    "--loglevel=INFO",
                    "--without-gossip",
                    "--without-mingle",
                    "--without-heartbeat",
                ],
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            processes.append(child)
            return child

        first = await start_worker(1)
        await asyncio.to_thread(app.send_task, "agent_platform.rule", args=[run_id], queue=queue, retry=False)
        assert await asyncio.to_thread(entered.wait, timeout=15), "首个 Worker 未进入真实 HTTP 取数"
        os.killpg(first.pid, signal.SIGKILL)
        await asyncio.to_thread(first.wait, timeout=5)
        release.set()
        runs = RunService(database, settings)
        until = time.monotonic() + 10
        while time.monotonic() < until:
            row = await runs.get(run_id, actor)
            if row.lease_until <= utcnow():
                break
            await asyncio.sleep(0.2)
        await runs.recover_due()
        recovered = await runs.get(run_id, actor)
        assert recovered.status == RunStatus.RETRY_WAIT
        async with database.sessions() as session:
            assert (
                await session.scalar(select(RunSnapshot).where(RunSnapshot.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery()))
                is None
            )
        await start_worker(2)
        await asyncio.to_thread(app.send_task, "agent_platform.rule", args=[run_id], queue=queue, retry=False)
        until = time.monotonic() + 20
        while time.monotonic() < until:
            result = await runs.get(run_id, actor)
            if result.status == RunStatus.SUCCEEDED:
                break
            await asyncio.sleep(0.2)
        assert result.status == RunStatus.SUCCEEDED, result.error
        assert result.result == {"count": 9}
        async with database.sessions() as session:
            attempts = (
                await session.scalars(
                    select(RunAttempt)
                    .where(RunAttempt.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery())
                    .order_by(RunAttempt.attempt)
                )
            ).all()
            assert [attempt.status for attempt in attempts] == ["LEASE_EXPIRED", "SUCCEEDED"]
            snapshot_row = await session.scalar(
                select(RunSnapshot).where(RunSnapshot.run_id == select(Run.id).where(Run.uid == run_id).scalar_subquery())
            )
            assert snapshot_row.attempt == 2
        assert calls == 2
        # 验证真实 prefork 子进程日志，不以 API 进程指标冒充 Worker 观测。
        records = [
            json.loads(line[line.index('{"event":"pool_metrics_snapshot"') :])
            for line in (tmp_path / "kill-worker-2.log").read_text().splitlines()
            if '{"event":"pool_metrics_snapshot"' in line
        ]
        assert any(
            record["process"]["role"] == "worker"
            and record["process"]["pid"] != os.getpid()
            and record["tenant_id"] == actor.tenant_id
            and record["connection_id"] == source["id"]
            and record["workload"] == "rule.online"
            and record["source_calls"] == 1
            and record["source_seconds"] > 0
            for record in records
        ), records
    finally:
        release.set()
        for child in processes:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    await asyncio.to_thread(child.wait, timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    await asyncio.to_thread(child.wait, timeout=5)
        for log in logs:
            log.close()
        await asyncio.to_thread(server.shutdown)
        await asyncio.to_thread(server.server_close)
        await asyncio.to_thread(thread.join, timeout=5)
