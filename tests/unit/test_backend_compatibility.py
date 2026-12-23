"""组合容器实际启动配置、无期限审批、分批搜索和配额兼容性。"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import SQLAlchemyError
from supervisor.options import ServerOptions

from agent_platform.api.open import router as open_router
from agent_platform.entrypoints import apollo_start, container_start
from agent_platform.entrypoints.runtime_health import CombinedRuntimeEnv
from agent_platform.modules.applications.budgets import (
    ApplicationBudgetService,
    BucketCharge,
    RedisBudget,
)
from agent_platform.modules.applications.evaluations import (
    AcceptanceRolledBack,
    ApplicationEvaluationService,
)
from agent_platform.modules.applications.models import ApplicationRateBucket
from agent_platform.modules.audit.http_rejection import record_http_rejection
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.service import DeliveryDefaults, _MessageSearch
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.workflows.execution import _ChildPolling
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, {"control": 1, "rule": 2, "agent": 2}),
        ({"CONCURRENCY": "3"}, {"control": 1, "rule": 3, "agent": 3}),
        (
            {"CONCURRENCY": "4", "AGENT_CONCURRENCY": "5", "CONTROL_CONCURRENCY": "2"},
            {"control": 2, "rule": 4, "agent": 5},
        ),
    ],
)
def test_image_command_isolates_queues(monkeypatch, overrides, expected):
    """沿 Dockerfile 的入口链渲染实际配置，不启动外部进程。"""
    environment = {f"AGENT_PLATFORM_WORKER_{key}": value for key, value in overrides.items()}
    prepared = AsyncMock()
    monkeypatch.setattr(container_start, "prepare_database", prepared)
    commands = {}

    def capture_supervisor(arguments):
        prepared.assert_awaited_once()
        options = ServerOptions()
        options.realize(arguments)
        for group in options.process_group_configs:
            for process in group.process_configs:
                if process.name.startswith("worker") and process.autostart:
                    commands[process.name] = process.command.split()

    def execute(program, command, merged):
        assert program == "python" and command[1:] == ["-m", CombinedRuntimeEnv.CONTAINER_MODULE]
        with patch.dict(os.environ, merged, clear=True):
            assert container_start.main() == 0
        raise SystemExit(0)

    monkeypatch.setattr(container_start.supervisord, "main", capture_supervisor)
    monkeypatch.setattr(os, "execvpe", execute)
    monkeypatch.setattr(
        sys, "argv", ["apollo_start", "python", "-m", CombinedRuntimeEnv.CONTAINER_MODULE]
    )
    with patch.dict(os.environ, environment, clear=True), pytest.raises(SystemExit) as exited:
        apollo_start.main()
    assert exited.value.code == 0
    assert set(commands) == {f"worker_{queue}" for queue in expected}
    for queue, concurrency in expected.items():
        args = commands[f"worker_{queue}"]
        assert args[args.index("-Q") + 1] == queue
        assert f"--concurrency={concurrency}" in args


def test_direct_legacy_entrypoint_warns(monkeypatch, capsys):
    monkeypatch.setattr(container_start, "prepare_database", AsyncMock())
    with patch.dict(os.environ, {"AGENT_PLATFORM_WORKER_CONCURRENCY": "3"}, clear=True):
        monkeypatch.setattr(container_start.supervisord, "main", lambda arguments: None)
        assert container_start.main() == 0
        assert os.environ["AGENT_PLATFORM_COMBINED_LEGACY_WORKER"] == "true"
        assert "混合 Worker" in capsys.readouterr().err


async def test_approval_without_parent_deadline_is_bounded_and_cancellable(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    polling = _ChildPolling(deadline=None, approval_wait_seconds=60)
    for _ in range(5):
        await polling.wait(RunStatus.WAITING_APPROVAL)
    assert [call.args[0] for call in sleep.await_args_list] == [2, 4, 8, 15, 15]
    polling._approval_until = asyncio.get_running_loop().time() - 1
    with pytest.raises(DomainError) as timeout:
        await polling.wait(RunStatus.WAITING_APPROVAL)
    assert timeout.value.code == "WORKFLOW_APPROVAL_TIMEOUT"
    await polling.wait(RunStatus.RUNNING)
    await polling.wait(RunStatus.WAITING_APPROVAL)
    sleep.assert_awaited_with(2)
    sleep.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await polling.wait(RunStatus.WAITING_APPROVAL)
    expired = _ChildPolling(
        deadline=datetime.now(UTC) - timedelta(seconds=1), approval_wait_seconds=60
    )
    with pytest.raises(DomainError) as deadline:
        await expired.wait(RunStatus.WAITING_APPROVAL)
    assert deadline.value.code == "DEADLINE_EXCEEDED"


def test_fragmented_balance_needs_one_whole_token():
    now = datetime.now(UTC)
    parts = ApplicationBudgetService._choices(
        BucketCharge(key="global:api", rate=10, capacity=10), None
    )
    rows = {
        part.key: ApplicationRateBucket(key=part.key, tokens=0.1, updated_at=now) for part in parts
    }
    rows[parts[0].key].tokens -= 1e-12
    assert ApplicationBudgetService._take_one(parts, rows, now) == {}
    rows[parts[0].key].tokens = 0.1
    assert ApplicationBudgetService._take_one(parts, rows, now) == dict.fromkeys(rows, 0)
    assert all(row.tokens == 0.1 for row in rows.values())


async def test_redis_timeout_falls_back_and_rejection_skips_mysql(monkeypatch):
    client = AsyncMock()
    client.execute_command.side_effect = [TimeoutError(), 0]
    with patch("agent_platform.modules.applications.budgets.Redis.from_url", return_value=client):
        redis = RedisBudget(
            SimpleNamespace(
                budget_timeout_seconds=1, redis_url="redis://example", budget_connections=1
            ),
            SimpleNamespace(broker_hash_tag="test", broker_cluster_enabled=False),
        )
    service = ApplicationBudgetService(Mock(), redis)
    debit = AsyncMock(return_value=True)
    monkeypatch.setattr(service, "_debit", debit)
    await service.charge(token=False)
    debit.assert_awaited_once()
    with pytest.raises(DomainError) as rejected:
        await service.charge(token=False)
    assert rejected.value.status_code == 429
    debit.assert_awaited_once()


async def test_exhausted_second_dimension_leaves_first_untouched():
    now = datetime.now(UTC)
    application = ApplicationRateBucket(key="application:1:api", tokens=3, updated_at=now)
    tenant = ApplicationRateBucket(key="tenant:t:api:0", tokens=0, updated_at=now)
    session = AsyncMock()
    session.scalars.return_value = [application, tenant]
    db = Mock()
    db.sessions.begin.return_value.__aenter__ = AsyncMock(return_value=session)
    db.sessions.begin.return_value.__aexit__ = AsyncMock(return_value=False)
    with patch(
        "agent_platform.modules.applications.budgets.database_now", AsyncMock(return_value=now)
    ):
        assert not await ApplicationBudgetService(db)._debit(
            [
                BucketCharge(key=application.key, capacity=3, rate=1),
                BucketCharge(key="tenant:t:api", capacity=10, rate=10),
            ],
            0,
        )
    assert application.tokens == 3
    assert tenant.tokens == 0


async def test_message_page_keeps_only_page_keys_and_counts_all_batches():
    """检查真实查询的键集游标、匹配边界和批量预算，末批命中计入总数。"""
    session = AsyncMock()
    session.get_bind = lambda: SimpleNamespace(dialect=mysql.dialect())
    now = datetime.now(UTC)
    batch_size = DeliveryDefaults.MESSAGE_BATCH_SIZE
    total_rows = 5005
    cursor = 0

    async def execute(statement):
        nonlocal cursor
        compiled = statement.compile(dialect=mysql.dialect())
        sql = str(compiled)
        assert "LIMIT" in sql and "OFFSET" not in sql and batch_size in compiled.params.values()
        assert sql.count("payload") == 1
        assert sql.count("result_delivery.tenant_id =") == 2
        if cursor:
            assert (
                "result_delivery.id <" in sql
                and total_rows - cursor + 1 in compiled.params.values()
            )
        batch = [
            SimpleNamespace(
                id=total_rows - index, created_at=now, matched=index in {0, 511, 512, 5001, 5004}
            )
            for index in range(cursor, min(cursor + batch_size, total_rows))
        ]
        cursor += len(batch)
        return SimpleNamespace(all=lambda: batch)

    session.execute.side_effect = execute
    search = _MessageSearch(
        tenant_id="t", message="A%_B", conditions=(ResultDelivery.tenant_id == "t",)
    )
    page, total = await search.page(session, limit=3, offset=1)
    assert total == 5 and page == [4494, 4493, 4]
    session.connection.assert_awaited_once_with(
        execution_options={"isolation_level": "REPEATABLE READ"}
    )
    assert session.execute.await_count == 10


@pytest.mark.parametrize(
    "template", [None, "/policies/{policy_id}/evaluations", "/policies/" + "x" * 160]
)
async def test_authenticated_rate_rejection_fits_index_and_keeps_safe_evidence(template):
    session = Mock()
    database = Mock()
    database.sessions.begin.return_value.__aenter__ = AsyncMock(return_value=session)
    database.sessions.begin.return_value.__aexit__ = AsyncMock(return_value=False)
    actor = SimpleNamespace(tenant_id="t", internal_id=42)
    path = "/rpc-api/riskcenter/policies/0197a213-82c1-49ee-ac7b-bd1c22f57c11/evaluations"
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(database=database)),
        state=SimpleNamespace(authenticated_actor=actor),
        scope={"route": SimpleNamespace(path=template)} if template else {},
        method="POST",
        url=SimpleNamespace(path=path + "/token/hidden"),
    )
    await record_http_rejection(request, 429, "APPLICATION_CONCURRENCY_LIMIT")
    session.add.assert_called_once()
    record = session.add.call_args.args[0]
    assert record.tenant_id == "t" and record.actor_id == 42
    assert record.category == "security" and record.outcome == "rejected"
    assert (
        record.resource_id == (template or path)[: AuditRecord.__table__.c.resource_id.type.length]
    )
    assert record.payload["path"] == path + "/token/[redacted]"
    assert record.payload["status"] == 429


@pytest.mark.parametrize("phase", ["write", "commit", "rollback"])
async def test_confirmed_rollback_and_uncertain_commit_audit(monkeypatch, phase):
    """写入回滚不创造受理事实；事务退出失败必须保留结果未知的独立安全审计。"""
    db = Mock()
    context = db.sessions.begin.return_value
    context.__aenter__ = AsyncMock(return_value=Mock())
    context.__aexit__ = AsyncMock(return_value=False)
    if phase != "write":
        context.__aexit__.side_effect = SQLAlchemyError("transaction failed")
    service = ApplicationEvaluationService(db, Mock())
    with pytest.raises(SQLAlchemyError) as failed:
        async with service._acceptance_transaction():
            if phase != "commit":
                raise SQLAlchemyError("private database exception")
    assert isinstance(failed.value, AcceptanceRolledBack) == (phase == "write")
    actor = SimpleNamespace(tenant_id="t", id="actor", internal_id=42)
    audit_database, audit_session = Mock(), Mock()
    audit_transaction = audit_database.sessions.begin.return_value
    audit_transaction.__aenter__ = AsyncMock(return_value=audit_session)
    audit_transaction.__aexit__ = AsyncMock(return_value=False)
    request = SimpleNamespace(
        method="POST",
        app=SimpleNamespace(state=SimpleNamespace(database=audit_database)),
        state=SimpleNamespace(authenticated_actor=actor, trace_id="trace"),
        url=SimpleNamespace(path="/rpc-api/riskcenter/policies/p/evaluations"),
    )
    access = SimpleNamespace(proof=SimpleNamespace(application_uid="application"))
    log = Mock()
    audit = AsyncMock()
    monkeypatch.setattr("agent_platform.modules.audit.http_rejection.write_event", log)
    monkeypatch.setattr(open_router, "record_http_rejection", audit)
    monkeypatch.setattr(ApplicationEvaluationService, "accept", AsyncMock(side_effect=failed.value))
    with pytest.raises(DomainError) as error:
        await open_router.evaluate("p", Mock(), access, db, Mock(), Mock(), request)
    assert error.value.status_code == 503 and error.value.code == "ACCEPTANCE_UNAVAILABLE"
    if phase == "write":
        assert request.state.rejection_audited
        assert log.call_args.args[1] == "security.application.acceptance_rolled_back"
        assert log.call_args.args[2]["application_id"] == "application"
        assert "private database exception" not in str(log.call_args)
        audit.assert_not_awaited()
        audit_session.add.assert_called_once()
        rejected = audit_session.add.call_args.args[0]
        assert rejected.trace_id == "trace" and rejected.actor_id == 42
        assert rejected.category == "security" and rejected.outcome == "failure"
        assert rejected.payload == {"method": "POST", "status": 503, "error_code": "HTTP_503"}
    else:
        audit_session.add.assert_not_called()
        log.assert_not_called()
        audit.assert_awaited_once_with(request, 503, "ACCEPTANCE_RESULT_UNKNOWN")


async def test_sqlserver_delivery_search_does_not_raise_isolation():
    """保持 RCSI 的 READ COMMITTED，分页期间不以 REPEATABLE READ 长持共享锁。"""
    session = AsyncMock()
    session.get_bind = lambda: SimpleNamespace(dialect=SimpleNamespace(name="mssql"))
    session.execute.return_value = SimpleNamespace(all=lambda: [])
    search = _MessageSearch(
        tenant_id="t", message="[a]", conditions=(ResultDelivery.tenant_id == "t",)
    )
    assert await search.page(session, limit=1, offset=0) == ([], 0)
    session.connection.assert_not_awaited()
