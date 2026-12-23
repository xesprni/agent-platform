"""真实 MySQL 核心闭环：发布 CAS、幂等、租约 fencing、租户与凭据边界。"""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, enroll_test_account, persisted_actor
from pwdlib import PasswordHash
from pydantic import JsonValue
from runtime_fixtures import human_access_token
from scoped_sessions import tenant_scoped_scans
from sqlalchemy import select, update
from sqlalchemy.engine import URL, make_url

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.changes.models import Change, Publication
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
    RollbackCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.models import Connection
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import LoginCommand, Permission
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import (
    CompleteRunCommand,
    EvaluationCommand,
    GenericRunCommand,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def _mysql_source(settings: Settings) -> URL:
    """两条取数用例固定使用 MySQL 协议，SQL Server 平台另接显式隔离的测试源。"""
    value = settings.database_url
    if settings.database_engine == "sqlserver":
        value = os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]
    url = make_url(value)
    assert url.drivername == "mysql+asyncmy"
    return url


@pytest.fixture
async def core():
    """每项测试独立租户与事件循环资源，不使用 SQLite 或 mock 数据库。"""
    settings = Settings().model_copy(update={"bootstrap_tenant_id": f"core-{new_id()}"})
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=settings.bootstrap_tenant_id)
    )
    yield database, settings, actor
    await database.close()


def bundle(value: int = 1) -> dict:
    """最小真实引擎候选，固定一个 ZEN 派生值。"""
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "feature",
                    "kind": "aggregate",
                    "config": {"expressions": {"score": str(value)}},
                },
                {"id": "result", "kind": "output", "bindings": {"score": "nodes.feature.score"}},
            ],
            "edges": [],
        },
    }


def current_numeric_source_fixture(raw: dict) -> dict:
    """仅本文件的无量纲整数合成来源，显式声明实际响应里的固定来源时间。

    本辅助不迁移业务数据、不推断单位；调用方的测试源约定全部输出为整数/单位1。
    真正来源查询仍需返回三个时间列，授权拒绝用例不产生源响应。
    """
    raw["schema_version"] = 2
    for operation in raw["operations"].values():
        operation["features"] = {
            name: {
                "value_schema": {"type": "integer"},
                "unit": "1",
                "window": {"kind": "none"},
                "missing": "fail",
                "freshness": {"kind": "bounded", "max_age_seconds": 31536000},
                "temporal": {
                    "kind": "source",
                    "event_time_path": "rows.0.event_time",
                    "available_at_path": "rows.0.available_at",
                    "watermark_path": "rows.0.watermark",
                },
            }
            for name in operation["outputs"]
        }
    data_ids = {node["id"] for node in raw["graph"]["nodes"] if node["kind"] == "data"}
    for node in raw["graph"]["nodes"]:
        properties = {
            name: {"type": "integer", "x-feature-unit": "1"}
            for name, path in node.get("bindings", {}).items()
            if path.startswith("nodes.") and path.split(".")[1] in data_ids
        }
        if properties:
            node.setdefault("config", {})["input_schema"] = {
                "type": "object",
                "properties": properties,
            }
    return raw


async def candidate(database, settings, actor, *, policy_id=None, base_version=None, value=1):
    """经正式服务创建并批准候选，不手工伪造 Review。"""
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        if policy_id is None:
            policy = await rules.create_policy(
                CreatePolicyCommand(name="测试策略", scenario=new_id()), actor
            )
            policy_id = policy.uid
        change = await rules.create(
            policy_id, CreateChangeCommand(bundle=bundle(value), base_version=base_version), actor
        )
        identifier = change.uid
        await rules.check(identifier, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(identifier, RevisionCommand(expected_revision=1), actor)
        await rules.approve(identifier, RevisionCommand(expected_revision=1), actor)
        return policy_id, identifier


async def published(core):
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        publication = await rules.publish(
            change_id, PublishCommand(idempotency_key=new_id()), actor
        )
        policy = await rules.get_policy(policy_id, actor)
        return policy, publication


def evaluation(scenario: str, request_id: str | None = None) -> EvaluationCommand:
    return EvaluationCommand(
        business_id="validation-business",
        request_id=request_id or new_id(),
        scenario=scenario,
        subject_id="person-1",
        event_time=datetime(2026, 1, 1, tzinfo=UTC),
        data={"amount": 10},
    )


async def test_approval_binds_exact_revision_and_requires_human(core):
    database, settings, actor = core
    policy_id, identifier = await candidate(database, settings, actor)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        changed = await rules.save(
            identifier, SaveChangeCommand(expected_revision=1, bundle=bundle(2)), actor
        )
        assert changed.revision == 2 and changed.check_report is None
        with pytest.raises(DomainError, match="校验"):
            await rules.publish(identifier, PublishCommand(idempotency_key=new_id()), actor)
        await session.rollback()
        await rules.check(identifier, RevisionCommand(expected_revision=2), actor)
        await rules.submit_review(identifier, RevisionCommand(expected_revision=2), actor)
        with pytest.raises(DomainError) as failure:
            await rules.approve(
                identifier,
                RevisionCommand(expected_revision=2),
                actor.model_copy(update={"kind": "service"}),
            )
        assert failure.value.code == "HUMAN_REVIEW_REQUIRED"
        await rules.approve(identifier, RevisionCommand(expected_revision=2), actor)
        publication = await rules.publish(
            identifier, PublishCommand(idempotency_key="stable"), actor
        )
        repeated = await rules.publish(identifier, PublishCommand(idempotency_key="stable"), actor)
        assert publication.uid == repeated.uid
        with pytest.raises(DomainError) as failure:
            await rules.save(
                identifier, SaveChangeCommand(expected_revision=1, bundle=bundle()), actor
            )
        assert failure.value.code == "REVISION_CONFLICT"


async def test_concurrent_publication_cas_and_fixed_running_version(core):
    database, settings, actor = core
    policy, initial = await published(core)
    runs = RunService(database, settings)
    old_run = await runs.submit(evaluation(policy.scenario), actor)
    _, first = await candidate(
        database, settings, actor, policy_id=policy.uid, base_version=1, value=2
    )
    _, second = await candidate(
        database, settings, actor, policy_id=policy.uid, base_version=1, value=3
    )

    async def publish(identifier):
        async with database.sessions() as session:
            return await RuleService(session, settings).publish(
                identifier, PublishCommand(idempotency_key=new_id()), actor
            )

    results = await asyncio.gather(publish(first), publish(second), return_exceptions=True)
    assert sum(isinstance(value, Publication) for value in results) == 1
    assert (
        sum(
            isinstance(value, DomainError) and value.code == "BASE_VERSION_CONFLICT"
            for value in results
        )
        == 1
    )
    assert (await runs.get(old_run.uid, actor)).policy_version == 1
    fresh = await runs.submit(evaluation(policy.scenario), actor)
    assert fresh.policy_version == 2
    async with database.sessions() as session:
        rollback = await RuleService(session, settings).rollback(
            policy.uid,
            RollbackCommand(
                target_version=1, expected_version=2, reason="验证回滚", idempotency_key=new_id()
            ),
            actor,
        )
        assert rollback.previous_version == 2
    assert (await runs.get(fresh.uid, actor)).policy_version == 2


async def test_concurrent_request_idempotency_client_scope_and_conflict(core):
    database, settings, actor = core
    policy, _ = await published(core)
    runs = RunService(database, settings)
    command = evaluation(policy.scenario)
    accepted = await asyncio.gather(*(runs.submit(command, actor) for _ in range(5)))
    assert len({row.uid for row in accepted}) == 1
    with pytest.raises(DomainError) as failure:
        await runs.submit(command.model_copy(update={"data": {"amount": 20}}), actor)
    assert failure.value.code == "IDEMPOTENCY_CONFLICT"
    another_actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="another")
    )
    another = await runs.submit(command, another_actor)
    assert another.uid != accepted[0].uid
    assert accepted[0].dispatch_state == "PENDING"


async def test_fencing_recovery_snapshot_immutability_and_cancel(isolated_recovery_sweep):
    core = isolated_recovery_sweep
    database, settings, actor = core
    policy, _ = await published(core)
    runs = RunService(database, settings)
    accepted = await runs.submit(evaluation(policy.scenario), actor)
    claims = await asyncio.gather(runs.claim(accepted.uid), runs.claim(accepted.uid))
    active = [claim for claim in claims if claim]
    assert len(active) == 1
    old = active[0]
    snapshots = DbSnapshotStore(database, old)
    await snapshots.put("operation:1", {"value": {"amount": 10}})
    with pytest.raises(DomainError) as failure:
        await snapshots.put("operation:1", {"value": {"amount": 20}})
    assert failure.value.code == "SNAPSHOT_IMMUTABLE"
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.uid == accepted.uid)
            .values(lease_until=utcnow() - timedelta(seconds=1))
        )
    await runs.recover_due()
    current = await runs.claim(accepted.uid)
    assert current and current.attempt == old.attempt + 1
    assert await DbSnapshotStore(database, current).get("operation:1") == {"value": {"amount": 10}}
    with pytest.raises(DomainError) as failure:
        await snapshots.put("operation:2", {"value": 5})
    assert failure.value.code == "STALE_ATTEMPT"
    outcome = CompleteRunCommand(
        result={"decision": "ALLOW"}, trace=[], bundle_digest=current.bundle_digest
    )
    with pytest.raises(DomainError):
        await runs.complete(old, outcome)
    await runs.cancel(accepted.uid, actor)
    with pytest.raises(DomainError):
        await runs.complete(current, outcome)
    assert (await runs.get(accepted.uid, actor)).status == RunStatus.CANCELLED


async def test_redelivery_retry_and_agent_no_lease_takeover(isolated_recovery_sweep):
    core = isolated_recovery_sweep
    database, settings, actor = core
    policy, _ = await published(core)
    runs = RunService(database, settings)
    accepted = await runs.submit(evaluation(policy.scenario), actor)
    assert accepted.uid in await runs.dispatchable(1000)
    assert accepted.uid not in await runs.dispatchable(1000)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.uid == accepted.uid)
            .values(last_dispatch_at=utcnow() - timedelta(seconds=60))
        )
    assert accepted.uid in await runs.dispatchable(1000)
    claim = await runs.claim(accepted.uid)
    assert claim
    await runs.fail(claim, DomainError("TEMPORARY", "暂时不可用"), retryable=True)
    assert (await runs.get(accepted.uid, actor)).status == RunStatus.RETRY_WAIT
    assert await runs.claim(accepted.uid) is None
    agent_run = await runs.submit_generic(
        GenericRunCommand(
            kind="AGENT",
            scenario="agent",
            request_id=new_id(),
            snapshot={"profile": 1},
            payload={"message": "测试"},
        ),
        actor,
    )
    agent_claim = await runs.claim(agent_run.uid, kind="AGENT")
    assert agent_claim
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.uid == agent_run.uid)
            .values(lease_until=utcnow() - timedelta(seconds=1))
        )
    await runs.recover_due()
    assert await runs.claim(agent_run.uid, kind="AGENT") is None
    assert (await runs.get(agent_run.uid, actor)).status == RunStatus.RECOVERY_PENDING


async def test_connection_ciphertext_snapshot_and_tenant_isolation(core):
    database, settings, actor = core
    async with database.sessions() as session:
        service = ConnectionService(session, settings)
        public = await service.create(
            CreateConnectionCommand(
                name="doris",
                kind="doris",
                config=ConnectionConfig(host="doris.example", database="risk"),
                credential=CredentialInput(username="readonly", password="sensitive-value"),
            ),
            actor,
        )
        assert "sensitive-value" not in json.dumps(public)
        row = await session.scalar(select(Connection).where(Connection.uid == public["id"]))
        assert row and "sensitive-value" not in row.credential_ciphertext
        snapshot = await service.snapshot(public["id"], 1, actor)
        credential, generation = await service.resolve_credentials(snapshot, actor.tenant_id)
        assert credential.password == "sensitive-value" and generation == 1
        tampered = snapshot.model_dump(mode="json")
        tampered["config"]["host"] = "attacker.example"
        with pytest.raises(DomainError) as failure:
            await service.validate_snapshot(tampered, actor)
        assert failure.value.code == "CONNECTION_SNAPSHOT_MISMATCH"
        with pytest.raises(DomainError):
            await service.resolve_credentials(snapshot, "another-tenant")


async def test_api_login_permissions_simulation_and_errors(core):
    database, settings, actor = core
    from agent_platform.modules.identity.service import IdentityService

    manager = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="manager", is_admin=True)
    )
    limited = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="limited",
            kind="service",
            permissions=frozenset({Permission.READ, Permission.EDIT, Permission.EXECUTE}),
        ),
    )
    async with database.sessions() as session:
        limited_key = (await IdentityService(session, settings).issue_key(limited.id, manager))[
            "api_key"
        ]
    password = "Only-for-integration-123!"
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == actor.internal_id)
            .values(
                kind="human",
                permissions=sorted(actor.permissions),
                password_hash=PasswordHash.recommended().hash(password),
            )
        )
    # API租户由部署固定；本例部署使用自己的随机隔离租户。
    app = create_app(settings.model_copy(update={"bootstrap_tenant_id": actor.tenant_id}))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/admin/riskcenter/policies")).status_code == 401
        login = await client.post(
            "/admin/riskcenter/auth/login",
            json={"username": actor.username, "password": password, "tenant_id": actor.tenant_id},
        )
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        pending = await client.get("/admin/riskcenter/policies")
        assert pending.status_code == 403 and pending.json()["error"]["code"] == "MFA_REQUIRED"
        grant = await enroll_test_account(
            database,
            settings,
            LoginCommand(username=actor.username, password=password, tenant_id=actor.tenant_id),
        )
        human_token = grant.response.access_token
        client.headers["Authorization"] = "Bearer " + human_token
        policy = await client.post("/admin/riskcenter/policies", json={"name": "API测试", "scenario": "api-test"})
        assert policy.status_code == 201, policy.text
        change = await client.post(
            f"/admin/riskcenter/policies/{policy.json()['id']}/changes", json={"bundle": bundle(7)}
        )
        identifier = change.json()["id"]
        # 即使服务身份持有执行权限，管理端点也只接受已完成第二因素验证的人工会话。
        client.headers["Authorization"] = "Bearer " + limited_key
        refused = await client.post(
            f"/admin/riskcenter/changes/{identifier}/simulate",
            json={"business_id": "validation-business", "expected_revision": 1, "inputs": {}},
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_REQUIRED"
        client.headers["Authorization"] = "Bearer " + human_token
        simulated = await client.post(
            f"/admin/riskcenter/changes/{identifier}/simulate",
            json={"business_id": "validation-business", "expected_revision": 1, "inputs": {}},
        )
        assert simulated.status_code == 200, simulated.text
        assert simulated.json()["result"] == {"score": 7}
        run = await client.get(f"/admin/riskcenter/runs/{simulated.json()['run_id']}")
        assert run.json()["status"] == "SUCCEEDED"
        invalid = await client.post("/admin/riskcenter/auth/login", json={"password": "do-not-echo-secret"})
        assert invalid.status_code == 422 and "do-not-echo-secret" not in invalid.text
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, limited.internal_id)
            assert identity is not None
            identity.permissions = [Permission.READ]
        client.headers["Authorization"] = "Bearer " + limited_key
        assert (
            await client.post("/admin/riskcenter/policies", json={"name": "拒绝", "scenario": "reject"})
        ).status_code == 403
        assert (await client.get(f"/admin/riskcenter/runs/{simulated.json()['run_id']}/trace")).status_code == 403


async def test_tool_transaction_rollback_includes_rule_side_effect(core):
    """外层收据事务回滚时，草稿不能提前提交产生孤儿副作用。"""
    database, settings, actor = core
    policy, _ = await published(core)
    identifier = None
    async with database.sessions() as session:
        rules = RuleService(session, settings, autocommit=False)
        change = await rules.create(
            policy.uid, CreateChangeCommand(bundle=bundle(2), base_version=1), actor
        )
        identifier = change.uid
        await rules.check(identifier, RevisionCommand(expected_revision=1), actor)
        await session.rollback()
    async with database.sessions() as session:
        from agent_platform.modules.changes.models import Change

        assert await session.scalar(select(Change).where(Change.uid == identifier)) is None


async def test_agent_pause_resume_keeps_monotonic_attempt_and_deadline(core):
    database, settings, actor = core
    service = RunService(database, settings)
    run = await accepted_agent_run(core, scenario="pause")
    first = await service.claim(run.uid, kind="AGENT")
    assert first
    await service.pause(first, {"reason": "等待人工批准"})
    paused = await service.get(run.uid, actor)
    assert paused.status == RunStatus.WAITING_APPROVAL
    assert paused.pause_payload == {"reason": "等待人工批准"}
    with pytest.raises(DomainError):
        await service.heartbeat(first)
    # 单写入者确认由 Agent 会话服务负责，此测试验证核心状态转换与预算重置。
    await service.resume(run.uid, actor, 300)
    second = await service.claim(run.uid, kind="AGENT")
    assert second and second.attempt == first.attempt + 1
    assert second.context.deadline > first.context.deadline


async def test_replay_uses_original_snapshots_and_reports_missing_features(core):
    """真实 SQL 采集一次，停用数据连接后回放仍成功；新依赖缺失不能实时补取。"""

    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget

    database, settings, actor = core
    url = _mysql_source(settings)
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        registered = await connections.create(
            CreateConnectionCommand(
                name="replay-source",
                kind="sql",
                config=ConnectionConfig(
                    host=url.host, port=url.port, database=url.database, tls=False, pool_size=1
                ),
                credential=CredentialInput(username=url.username, password=url.password),
            ),
            actor,
        )
        snapshot = await connections.snapshot(registered["id"], 1, actor)
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="回放", scenario=new_id()), actor
        )
        policy_id = policy.uid
    graph = {
        "connections": {"source": snapshot.model_dump(mode="json")},
        "operations": {
            "value": {
                "connection_ref": "source",
                "query": "SELECT :amount AS amount, '2026-10-23T00:00:00Z' AS event_time, '2026-10-23T00:00:00Z' AS available_at, '2026-10-23T00:00:00Z' AS watermark",
                "outputs": {"amount": "rows.0.amount"},
            }
        },
        "graph": {
            "nodes": [
                {
                    "id": "data",
                    "kind": "data",
                    "config": {"operation_ref": "value"},
                    "bindings": {"amount": "request.amount"},
                },
                {"id": "output", "kind": "output", "bindings": {"amount": "nodes.data.amount"}},
            ],
            "edges": [],
        },
    }
    graph = current_numeric_source_fixture(graph)
    async with database.sessions() as session:
        source_change = await RuleService(session, settings).create(
            policy_id, CreateChangeCommand(bundle=graph), actor
        )
        source_change_uid = source_change.uid
    runtime = Runtime(database, settings)
    try:
        source = await SimulationService(database, settings, runtime.policy_runner).evaluate(
            SimulationTarget(id=source_change_uid, policy_id=policy_id, bundle=graph),
            {"amount": 42},
            actor,
            business_id="validation-business",
        )
    finally:
        await runtime.close()
    async with database.sessions.begin() as session:
        await session.execute(
            update(Connection).where(Connection.uid == registered["id"]).values(enabled=False)
        )
    service = ReplayService(database, settings)
    command = ReplayCommand(source_run_id=source["run_id"], idempotency_key=new_id())
    report = await service.evaluate(command, actor)
    assert report["status"] == "SUCCEEDED" and report["result"] == {"amount": 42}
    assert report["coverage"]["status"] == "COMPLETE" and report["behavior_changed"] is False
    assert report["labels"]["accuracy"] is None
    assert (await service.evaluate(command, actor))["run_id"] == report["run_id"]
    operations = graph["operations"]
    assert isinstance(operations, dict)
    operation = operations["value"]
    assert isinstance(operation, dict)
    operation["query"] = "SELECT :amount + 1 AS amount"
    async with database.sessions() as session:
        candidate = await RuleService(session, settings).create(
            policy_id, CreateChangeCommand(bundle=graph), actor
        )
    missing = await service.evaluate(
        ReplayCommand(
            source_run_id=source["run_id"],
            candidate_change_id=candidate.uid,
            idempotency_key=new_id(),
        ),
        actor,
    )
    assert missing["status"] == "FAILED"
    assert missing["error"]["code"] == "SNAPSHOT_MISSING"
    assert missing["coverage"]["status"] == "INCOMPLETE"


async def test_agent_rule_tools_atomic_idempotency_permissions_and_publish(core):
    """工具恢复、并发调用、改参、撤权、Profile 范围与人工批准均由真库验证。"""
    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.modules.agents.models import AgentToolReceipt
    from agent_platform.modules.agents.schemas import (
        AgentConfig,
        ResourcePermissions,
        ScopedToolOptions,
    )
    from agent_platform.modules.agents.tools.rules import RULE_TOOL_SCHEMAS, RuleToolGateway
    from agent_platform.modules.changes.models import Change

    database, settings, actor = core
    operator = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="rule-operator",
            kind="service",
            permissions=actor.permissions - {Permission.REVIEW},
        ),
    )
    policy, _ = await published(core)
    service = RunService(database, settings)
    config = AgentConfig(
        tools=ScopedToolOptions(
            builtin=[name for name in RULE_TOOL_SCHEMAS if name != "rules.create_policy"]
        ),
        permissions=ResourcePermissions(policy_ids=[policy.uid]),
    )
    parent = await accepted_agent_run(
        (database, settings, operator), config, scenario="rules-tools"
    )
    claim = await service.claim(parent.uid, kind="AGENT")
    assert claim
    runtime = Runtime(database, settings)
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    arguments = {"policy_id": policy.uid, "bundle": bundle(8), "base_version": 1}
    try:
        first, repeated = await asyncio.gather(
            *(
                gateway.run("rules.create_draft", arguments, "same-call", claim, config)
                for _ in range(2)
            )
        )
        assert first["id"] == repeated["id"]
        draft_id = first["id"]
        assert isinstance(draft_id, str)
        async with database.sessions() as session:
            rows = (
                await session.scalars(select(Change).where(Change.policy_id == policy.id))
            ).all()
            assert len(rows) == 2  # 初始发布候选 + 此次唯一工具候选。
        with pytest.raises(DomainError) as failure:
            await gateway.run(
                "rules.create_draft", {**arguments, "bundle": bundle(9)}, "same-call", claim, config
            )
        assert failure.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
        with pytest.raises(DomainError) as failure:
            await gateway.run(
                "rules.approve", {"change_id": first["id"]}, "forbidden", claim, config
            )
        assert failure.value.code == "TOOL_NOT_ALLOWED"
        empty_scope = config.model_copy(update={"permissions": ResourcePermissions()})
        with pytest.raises(DomainError) as failure:
            await gateway.run(
                "rules.get", {"policy_id": policy.uid}, "wrong-scope", claim, empty_scope
            )
        assert failure.value.code == "POLICY_SCOPE_FORBIDDEN"
        revision = {"change_id": first["id"], "expected_revision": 1}
        await gateway.run("rules.check", revision, "check", claim, config)
        await gateway.run("rules.submit_review", revision, "submit", claim, config)
        with pytest.raises(DomainError) as failure:
            await gateway.run("rules.publish", {"change_id": first["id"]}, "publish", claim, config)
        assert failure.value.code == "APPROVAL_REQUIRED"
        async with database.sessions() as session:
            await RuleService(session, settings).approve(
                draft_id, RevisionCommand(expected_revision=1), actor
            )
        published_result = await gateway.run(
            "rules.publish", {"change_id": first["id"]}, "publish", claim, config
        )
        assert published_result["version"] == 2
        assert published_result["storage"] == "mysql"
        assert not {"mirror_status", "commit_sha"} & published_result.keys()
        assert (
            await gateway.run("rules.publish", {"change_id": first["id"]}, "publish", claim, config)
            == published_result
        )
        # 升级前已保存的工具回执是历史事实，重放不能改写为新响应形状或重复发布。
        legacy_receipt = {key: value for key, value in published_result.items() if key != "storage"}
        legacy_receipt["mirror_status"] = "PENDING"
        async with database.sessions.begin() as session:
            old_receipt = await session.scalar(
                select(AgentToolReceipt).where(
                    AgentToolReceipt.run_id == parent.id,
                    AgentToolReceipt.tool_call_id == "publish",
                )
            )
            old_receipt.result = legacy_receipt
        assert (
            await gateway.run("rules.publish", {"change_id": first["id"]}, "publish", claim, config)
            == legacy_receipt
        )
        async with database.sessions.begin() as session:
            identity = await session.get(Identity, operator.internal_id)
            assert identity is not None
            identity.permissions = [Permission.READ]
        with pytest.raises(DomainError) as failure:
            await gateway.run("rules.create_draft", arguments, "same-call", claim, config)
        assert failure.value.code == "FORBIDDEN"  # 即使有缓存回执，撤权仍即时生效。
        async with database.sessions() as session:
            receipt = await session.scalar(
                select(AgentToolReceipt).where(
                    AgentToolReceipt.run_id == parent.id,
                    AgentToolReceipt.tool_call_id == "same-call",
                )
            )
            assert receipt and receipt.result["id"] == first["id"]
    finally:
        await runtime.close()


async def test_agent_simulation_receipt_reuses_fixed_child_run(core):
    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.modules.agents.schemas import (
        AgentConfig,
        ResourcePermissions,
        ScopedToolOptions,
    )
    from agent_platform.modules.agents.tools.rules import RuleToolGateway

    database, settings, actor = core
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == actor.internal_id)
            .values(kind="human", permissions=sorted(actor.permissions))
        )
    policy_id, change_id = await candidate(database, settings, actor, value=12)
    service = RunService(database, settings)
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.simulate"]),
        permissions=ResourcePermissions(policy_ids=[policy_id]),
    )
    parent = await accepted_agent_run(core, config, scenario="simulation-tools")
    claim = await service.claim(parent.uid, kind="AGENT")
    assert claim
    runtime = Runtime(database, settings)
    try:
        gateway = RuleToolGateway(database, settings, runtime.policy_runner)
        arguments = {
            "business_id": "validation-business",
            "change_id": change_id,
            "expected_revision": 1,
            "inputs": {},
        }
        first = await gateway.run("rules.simulate", arguments, "simulate", claim, config)
        # 模拟子 run 已提交成功，但父回执最终提交前进程退出的恢复窗口。
        from agent_platform.modules.agents.models import AgentToolReceipt

        async with database.sessions.begin() as session:
            receipt = await session.scalar(
                select(AgentToolReceipt).where(
                    AgentToolReceipt.run_id == parent.id,
                    AgentToolReceipt.tool_call_id == "simulate",
                )
            )
            receipt.result = {"receipt_status": "PENDING", "run_id": first["run_id"]}
        second = await gateway.run("rules.simulate", arguments, "simulate", claim, config)
        assert first == second and first["result"] == {"score": 12}
        async with database.sessions() as session:
            simulations = (
                await session.scalars(
                    select(Run).where(Run.tenant_id == actor.tenant_id, Run.kind == "SIMULATION")
                )
            ).all()
            assert len(simulations) == 1
        await service.cancel(parent.uid, actor)
        with pytest.raises(DomainError) as failure:
            await gateway.run("rules.simulate", arguments, "simulate", claim, config)
        assert failure.value.code == "STALE_ATTEMPT"
    finally:
        await runtime.close()


async def test_scheduled_rule_requires_published_snapshot_and_pins_retry_budget(core):
    """通用调度入口不能执行任意未审核包，单 run 重试预算在数据库固定。"""
    from agent_platform.modules.policies.models import PolicyVersion

    database, settings, actor = core
    policy, _ = await published(core)
    async with database.sessions() as session:
        version = await session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == policy.id, PolicyVersion.version == 1
            )
        )
    runs = RunService(database, settings)
    command = GenericRunCommand(
        business_id="validation-business",
        kind="RULE",
        mode="SCHEDULED",
        request_id=new_id(),
        scenario=policy.scenario,
        policy_id=policy.uid,
        policy_version=1,
        snapshot=version.bundle,
        payload={"amount": 5},
        max_attempts=1,
    )
    with pytest.raises(DomainError) as failure:
        await runs.submit_generic(command.model_copy(update={"snapshot": bundle(900)}), actor)
    assert failure.value.code == "VERSION_NOT_PUBLISHED"
    accepted = await runs.submit_generic(command, actor)
    assert accepted.max_attempts == 1 and accepted.policy_version == 1
    claim = await runs.claim(accepted.uid)
    assert claim
    await runs.fail(claim, DomainError("TEMPORARY", "短暂不可用"), retryable=True)
    assert (await runs.get(accepted.uid, actor)).status == RunStatus.FAILED


async def test_required_checks_use_exact_simulation_and_replay_evidence(core):
    """门禁读取真实运行而非自报状态；样例/回放与候选 revision、摘要共同绑定。"""
    from agent_platform.modules.changes.checks import CheckRequirements, FixedSample
    from agent_platform.modules.changes.schemas import CheckCommand
    from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
    from agent_platform.orchestration.policy_runner import PolicyRunner

    database, settings, actor = core
    requirements = CheckRequirements(
        fixed_samples_required=True,
        historical_replay_required=True,
        fixed_samples=[
            FixedSample(
                id="score-case",
                inputs={"business_id": "validation-business", "amount": 10},
                expected_result={"score": 1},
            )
        ],
    )
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(
                name="强制证据", scenario=new_id(), check_requirements=requirements
            ),
            actor,
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        change_id, policy_id = change.uid, policy.uid
        fixed_bundle = change.bundle
        checked = await rules.check(change_id, CheckCommand(expected_revision=1), actor)
        assert checked.check_report is not None
        assert not checked.check_report["passed"]
        assert [item["status"] for item in checked.check_report["checks"]] == [
            "PASSED",
            "NOT_RUN",
            "NOT_RUN",
        ]
        with pytest.raises(DomainError, match="校验"):
            await rules.submit_review(change_id, RevisionCommand(expected_revision=1), actor)
        await session.rollback()
    result = await SimulationService(database, settings, PolicyRunner()).evaluate(
        SimulationTarget(id=change_id, policy_id=policy_id, bundle=fixed_bundle, revision=1),
        {"amount": 10},
        actor,
        business_id="validation-business",
    )
    replay = await ReplayService(database, settings).evaluate(
        ReplayCommand(
            source_run_id=str(result["run_id"]),
            candidate_change_id=change_id,
            idempotency_key=new_id(),
        ),
        actor,
    )
    assert replay["status"] == RunStatus.SUCCEEDED
    command = CheckCommand(
        expected_revision=1,
        fixed_sample_runs={"score-case": result["run_id"]},
        replay_run_ids=[replay["run_id"]],
    )
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        checked = await rules.check(change_id, command, actor)
        assert checked.check_report is not None
        assert checked.check_report["passed"]
        report = checked.check_report
        await rules.submit_review(change_id, RevisionCommand(expected_revision=1), actor)
        await rules.approve(change_id, RevisionCommand(expected_revision=1), actor)
        with pytest.raises(DomainError, match="报告"):
            await rules.check(change_id, command, actor)
        await session.rollback()
    # 即使报告仍写 passed，审批绑定摘要也阻止使用另一份报告发布。
    from agent_platform.modules.changes.models import Change, Review
    from agent_platform.shared.json import digest

    async with database.sessions.begin() as session:
        review = await session.scalar(
            select(Review).where(
                Review.change_id.in_(select(Change.id).where(Change.uid == change_id))
            )
        )
        assert review.report_digest == digest(report) and review.base_version is None
        await session.execute(
            update(Change)
            .where(Change.uid == change_id)
            .values(check_report={**report, "runtime": "altered"})
        )
    async with database.sessions() as session:
        with pytest.raises(DomainError, match="可信批准"):
            await RuleService(session, settings).publish(
                change_id, PublishCommand(idempotency_key=new_id()), actor
            )
    async with database.sessions.begin() as session:
        await session.execute(
            update(Change).where(Change.uid == change_id).values(check_report=report)
        )
    async with database.sessions() as session:
        publication = await RuleService(session, settings).publish(
            change_id, PublishCommand(idempotency_key=new_id()), actor
        )
        assert publication.version == 1


async def test_human_rejection_invalidates_revision_and_preserves_review(core):
    """拒绝是可信人工事实；旧 revision/报告不能再次送审或被认为批准。"""
    from agent_platform.modules.changes.models import Review, ReviewDecision
    from agent_platform.modules.changes.schemas import RejectCommand

    database, settings, actor = core
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="拒绝测试", scenario=new_id()), actor
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle()), actor)
        identifier = change.uid
        await rules.check(identifier, RevisionCommand(expected_revision=1), actor)
        await rules.submit_review(identifier, RevisionCommand(expected_revision=1), actor)
        command = RejectCommand(expected_revision=1, reason="需要补充边界样例")
        with pytest.raises(DomainError, match="人工"):
            await rules.reject(identifier, command, actor.model_copy(update={"kind": "service"}))
        await session.rollback()
        rejected = await rules.reject(identifier, command, actor)
        assert (
            rejected.status == "DRAFT" and rejected.revision == 2 and rejected.check_report is None
        )
        review = await session.scalar(
            select(Review).where(
                Review.change_id.in_(select(Change.id).where(Change.uid == identifier))
            )
        )
        assert review.decision == ReviewDecision.REJECT and review.reason == command.reason
        with pytest.raises(DomainError, match="草稿已被修改"):
            await rules.submit_review(identifier, RevisionCommand(expected_revision=1), actor)
        await session.rollback()
        await rules.check(identifier, RevisionCommand(expected_revision=2), actor)
        await rules.submit_review(identifier, RevisionCommand(expected_revision=2), actor)
        await rules.approve(identifier, RevisionCommand(expected_revision=2), actor)
        published = await rules.publish(identifier, PublishCommand(idempotency_key=new_id()), actor)
        assert published.version == 1
        reviews = (
            await session.scalars(
                select(Review)
                .where(Review.change_id.in_(select(Change.id).where(Change.uid == identifier)))
                .order_by(Review.revision)
            )
        ).all()
        assert [review.decision for review in reviews] == [
            ReviewDecision.REJECT,
            ReviewDecision.APPROVE,
        ]


@pytest.fixture
async def isolated_recovery_sweep(core):
    """真实扫描仍有界并锁行，仅隔离本项租户，避免旧合成数据挤占或被修改。

    与控制指标集成测试的会话隔离方式一致，不替换 RunService 或返回模拟结果。
    独立 Session 子类只影响本 fixture，退出后移除监听并恢复原工厂。
    """
    database, _, actor = core
    with tenant_scoped_scans(database, actor.tenant_id):
        yield core


async def test_agent_recovery_sweep_preserves_claim_until_owner_stops(isolated_recovery_sweep):
    """租约过期只进入待恢复；确认旧 writer 停止的原持有者才可收尾 deadline。"""
    database, settings, actor = isolated_recovery_sweep
    runs = RunService(database, settings)
    row = await runs.submit_generic(
        GenericRunCommand(
            kind="AGENT",
            mode="CHAT",
            request_id=new_id(),
            scenario="agent.recovery",
            payload={},
            snapshot={},
            deadline_seconds=60,
        ),
        actor,
    )
    claim = await runs.claim(row.uid, kind="AGENT")
    assert claim is not None
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.uid == row.uid)
            .values(lease_until=utcnow() - timedelta(seconds=1))
        )
    assert await runs.mark_recovery_pending() >= 1
    current = await runs.get(row.uid, actor)
    assert (
        current.status == RunStatus.RECOVERY_PENDING
        and current.attempt_token == claim.context.attempt_token
    )
    assert await runs.claim(row.uid, kind="AGENT") is None
    assert not await runs.expire_owned(claim)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.uid == row.uid).values(deadline=utcnow() - timedelta(seconds=1))
        )
    assert await runs.claim(row.uid, kind="AGENT") is None
    assert (await runs.get(row.uid, actor)).status == RunStatus.RECOVERY_PENDING
    assert await runs.expire_owned(claim)
    assert (await runs.get(row.uid, actor)).status == RunStatus.TIMED_OUT


async def test_fixed_sample_failure_and_previous_revision_evidence_are_blocked(core):
    """运行成功不等于样例通过，内容变化也不能沿用旧候选证据。"""
    from agent_platform.modules.changes.checks import CheckRequirements, FixedSample
    from agent_platform.modules.changes.schemas import CheckCommand
    from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
    from agent_platform.orchestration.policy_runner import PolicyRunner

    database, settings, actor = core
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(
                name="输出断言",
                scenario=new_id(),
                check_requirements=CheckRequirements(
                    fixed_samples_required=True,
                    fixed_samples=[
                        FixedSample(
                            id="expected-score",
                            inputs={"business_id": "validation-business"},
                            expected_result={"score": 2},
                        )
                    ],
                ),
            ),
            actor,
        )
        change = await rules.create(policy.uid, CreateChangeCommand(bundle=bundle(1)), actor)
        identifier, policy_id = change.uid, policy.uid
        fixed_bundle = change.bundle
    simulation = SimulationService(database, settings, PolicyRunner())
    result = await simulation.evaluate(
        SimulationTarget(id=identifier, policy_id=policy_id, bundle=fixed_bundle, revision=1),
        {},
        actor,
        business_id="validation-business",
    )
    evidence = {"expected-score": result["run_id"]}
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        checked = await rules.check(
            identifier, CheckCommand(expected_revision=1, fixed_sample_runs=evidence), actor
        )
        assert checked.check_report is not None
        assert checked.check_report["checks"][1]["status"] == "FAILED"
        assert not checked.check_report["passed"]
        saved = await rules.save(
            identifier, SaveChangeCommand(expected_revision=1, bundle=bundle(2)), actor
        )
        corrected_bundle = saved.bundle
        with pytest.raises(DomainError, match="确切候选"):
            await rules.check(
                identifier, CheckCommand(expected_revision=2, fixed_sample_runs=evidence), actor
            )
    corrected = await simulation.evaluate(
        SimulationTarget(id=identifier, policy_id=policy_id, bundle=corrected_bundle, revision=2),
        {},
        actor,
        business_id="validation-business",
    )
    async with database.sessions() as session:
        checked = await RuleService(session, settings).check(
            identifier,
            CheckCommand(
                expected_revision=2, fixed_sample_runs={"expected-score": corrected["run_id"]}
            ),
            actor,
        )
        assert checked.check_report is not None
        assert checked.check_report["passed"]


async def test_generic_run_api_does_not_expose_or_cancel_other_users_agent_runs(core):
    """同租户不同账号不能绕过会话归属经通用运行入口读取或取消 Agent。"""
    database, settings, owner = core
    other = await persisted_actor(
        database, ActorFixtureOptions(tenant_id=owner.tenant_id, username="other")
    )
    owner_token = await human_access_token(database, settings, owner)
    other_token = await human_access_token(database, settings, other)
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="目录策略", scenario=new_id()), owner
        )
    service = RunService(database, settings)
    agent = await service.submit_generic(
        GenericRunCommand(
            kind="AGENT",
            mode="CHAT",
            request_id=new_id(),
            scenario="agent.private",
            payload={"input": "private message"},
            snapshot={},
        ),
        owner,
    )
    shared = await service.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            request_id=new_id(),
            scenario="rule.shared",
            payload={},
            snapshot=bundle(),
            policy_id=policy.uid,
        ),
        owner,
    )
    private_children = [
        await service.submit_generic(
            GenericRunCommand(
                business_id="validation-business"
                if kind in {"RULE", "SIMULATION", "REPLAY"}
                else None,
                kind=kind,
                mode=mode,
                policy_id=policy.uid,
                request_id=new_id(),
                scenario="agent.private.child",
                payload={"input": "private derived input"},
                snapshot=bundle(),
            ),
            owner,
        )
        for kind, mode in [("SIMULATION", "AGENT_SIMULATION"), ("REPLAY", "AGENT_REPLAY")]
    ]
    for child in private_children:
        with pytest.raises(DomainError):
            await service.get(child.uid, other)
    for operation in (service.get, service.cancel):
        with pytest.raises(DomainError) as denied:
            await operation(agent.uid, other)
        assert denied.value.status_code == 404
    assert (await service.get(shared.uid, other)).uid == shared.uid
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + other_token},
        ) as client,
    ):
        listing = await client.get("/admin/riskcenter/runs")
        assert listing.status_code == 200
        assert {item["id"] for item in listing.json()["items"]} == {shared.uid}
        filtered = await client.get("/admin/riskcenter/runs?kind=SIMULATION&status=QUEUED&limit=10")
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert [item["id"] for item in filtered.json()["items"]] == [shared.uid]
        assert (await client.get("/admin/riskcenter/runs?kind=AGENT&limit=100")).json() == {
            "items": [],
            "total": 0,
        }
        assert (await client.get("/admin/riskcenter/runs?kind=UNKNOWN")).status_code == 422
        assert (await client.get("/admin/riskcenter/runs?kind=SIMULATION&offset=1&limit=1")).json() == {
            "items": [],
            "total": 1,
        }
        policy_filter = f"/admin/riskcenter/runs?kind=SIMULATION&policy_id={policy.uid}"
        policy_listing = (await client.get(policy_filter)).json()
        assert policy_listing["total"] == 1
        assert policy_listing["items"][0]["policy_name"] == "目录策略"
        assert (await client.get(f"/admin/riskcenter/runs?policy_id={new_id()}")).json() == {
            "items": [],
            "total": 0,
        }
        assert (await client.get("/admin/riskcenter/runs?policy_id=")).status_code == 422
        for child in private_children:
            assert (await client.get(f"/admin/riskcenter/runs/{child.uid}")).status_code == 404
            assert (await client.get(f"/admin/riskcenter/runs/{child.uid}/snapshots")).status_code == 404
        for suffix in ("", "/trace", "/snapshots"):
            assert (await client.get(f"/admin/riskcenter/runs/{agent.uid}{suffix}")).status_code == 404
        assert (await client.get(f"/admin/riskcenter/risk/evaluations/{agent.uid}")).status_code == 404
        assert (await client.post(f"/admin/riskcenter/runs/{agent.uid}/cancel")).status_code == 404
        client.headers["Authorization"] = "Bearer " + owner_token
        # 同一筛选的两页不能重叠；总数始终含本人可见的全部匹配记录。
        first = (await client.get(policy_filter + "&limit=1")).json()
        second = (await client.get(policy_filter + "&limit=1&offset=1")).json()
        assert first["total"] == second["total"] == 2
        assert {first["items"][0]["id"], second["items"][0]["id"]} == {
            shared.uid,
            private_children[0].uid,
        }
        assert (await client.get("/admin/riskcenter/runs?kind=SIMULATION&status=FAILED")).json() == {
            "items": [],
            "total": 0,
        }
        assert (await client.get(f"/admin/riskcenter/runs/{agent.uid}")).status_code == 200
        # 无关联、跨租户关联和已缺失的策略均不能丢失运行或泄露名称。
        async with database.sessions() as session:
            foreign_policy = await RuleService(session, settings).create_policy(
                CreatePolicyCommand(name="其他租户策略", scenario=new_id()),
                owner.model_copy(update={"tenant_id": new_id()}),
            )
        for policy_id in (None, foreign_policy.id):
            unmatched = await service.submit_generic(
                GenericRunCommand(
                    business_id="validation-business",
                    kind="SIMULATION",
                    request_id=new_id(),
                    scenario="unmatched",
                    payload={},
                    snapshot=bundle(),
                ),
                owner,
            )
            # 显式构造历史孤立/跨租户关联；新接受入口现时验证策略，不再接受这些坏引用。
            async with database.sessions.begin() as session:
                historical = await session.scalar(select(Run).where(Run.uid == unmatched.uid))
                historical.policy_id = policy_id
            listing = (await client.get("/admin/riskcenter/runs?kind=SIMULATION")).json()
            item = next(row for row in listing["items"] if row["id"] == unmatched.uid)
            assert item["policy_name"] is None
        assert (await client.get(policy_filter)).json()["total"] == 2
        cancel = await client.post(f"/admin/riskcenter/runs/{agent.uid}/cancel")
        assert (
            cancel.status_code == 409 and cancel.json()["error"]["code"] == "AGENT_CANCEL_REQUIRED"
        )
    assert (await service.get(agent.uid, owner)).status == RunStatus.QUEUED


async def test_agent_simulation_requires_data_read_and_actual_connection_ids(core):
    """模拟不能借候选取数绕过 Profile 连接范围，缓存回执也重新验证权限。"""

    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.modules.agents.models import AgentToolReceipt
    from agent_platform.modules.agents.schemas import (
        AgentConfig,
        ResourcePermissions,
        ScopedToolOptions,
    )
    from agent_platform.modules.agents.tools.rules import RuleToolGateway
    from agent_platform.modules.runs.simulation import SimulationService

    database, settings, actor = core
    operator = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="simulation-operator",
            kind="service",
            permissions=actor.permissions - {Permission.REVIEW},
        ),
    )
    url = _mysql_source(settings)
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        registered = await connections.create(
            CreateConnectionCommand(
                name="模拟权限测试",
                kind="sql",
                config=ConnectionConfig(
                    host=url.host, port=url.port, database=url.database, tls=False
                ),
                credential=CredentialInput(username=url.username, password=url.password),
            ),
            actor,
        )
        snapshot = await connections.snapshot(registered["id"], 1, actor)
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="连接授权", scenario=new_id()), actor
        )
        graph = {
            "connections": {"logical-alias": snapshot.model_dump(mode="json")},
            "operations": {
                "amount": {
                    "connection_ref": "logical-alias",
                    "query": "SELECT :amount AS amount, '2026-10-23T00:00:00Z' AS event_time, '2026-10-23T00:00:00Z' AS available_at, '2026-10-23T00:00:00Z' AS watermark",
                    "outputs": {"amount": "rows.0.amount"},
                }
            },
            "graph": {
                "nodes": [
                    {
                        "id": "data",
                        "kind": "data",
                        "config": {"operation_ref": "amount"},
                        "bindings": {"amount": "request.amount"},
                    },
                    {"id": "out", "kind": "output", "bindings": {"amount": "nodes.data.amount"}},
                ],
                "edges": [],
            },
        }
        graph = current_numeric_source_fixture(graph)
        baseline = await rules.create(policy.uid, CreateChangeCommand(bundle=graph), actor)
        revision = RevisionCommand(expected_revision=1)
        await rules.check(baseline.uid, revision, actor)
        await rules.submit_review(baseline.uid, revision, actor)
        await rules.approve(baseline.uid, revision, actor)
        await rules.publish(baseline.uid, PublishCommand(idempotency_key=new_id()), actor)
        change = await rules.create(
            policy.uid, CreateChangeCommand(bundle=graph, base_version=1), actor
        )
        policy_id, change_id = policy.uid, change.uid
    runs = RunService(database, settings)
    config = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.simulate"]),
        permissions=ResourcePermissions(policy_ids=[policy_id], connection_ids=[snapshot.id]),
    )
    parent = await accepted_agent_run(
        (database, settings, operator), config, scenario="agent.simulate.scope"
    )
    claim = await runs.claim(parent.uid, kind="AGENT")
    assert claim is not None
    runtime = Runtime(database, settings)
    gateway = RuleToolGateway(database, settings, runtime.policy_runner)
    args: dict[str, JsonValue] = {
        "business_id": "validation-business",
        "change_id": change_id,
        "expected_revision": 1,
        "inputs": {"amount": 42},
    }
    try:
        with pytest.raises(DomainError) as denied:
            await gateway.run(
                "rules.simulate",
                args,
                "simulation",
                claim,
                config.model_copy(
                    update={
                        "permissions": ResourcePermissions(
                            policy_ids=[policy_id], connection_ids=["logical-alias"]
                        )
                    }
                ),
            )
        assert denied.value.code == "CONNECTION_SCOPE_FORBIDDEN"
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id)
                )
                is None
            )
        config.permissions.connection_ids = [snapshot.id]
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity)
                .where(Identity.id == operator.internal_id)
                .values(permissions=sorted(operator.permissions - {Permission.DATA_READ}))
            )
        with pytest.raises(DomainError) as denied:
            await gateway.run("rules.simulate", args, "simulation", claim, config)
        assert denied.value.code == "FORBIDDEN"
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity)
                .where(Identity.id == operator.internal_id)
                .values(permissions=sorted(operator.permissions))
            )
        async with database.sessions() as session:
            changed_query = json.loads(json.dumps(graph))
            changed_query["operations"]["amount"]["query"] = "SELECT secret FROM private_table"
            unsafe = await RuleService(session, settings).create(
                policy_id, CreateChangeCommand(bundle=changed_query, base_version=1), actor
            )
            unsafe_id = unsafe.uid
        with pytest.raises(DomainError) as denied:
            await gateway.run(
                "rules.simulate", {**args, "change_id": unsafe_id}, "unsafe", claim, config
            )
        assert denied.value.code == "SIMULATION_OPERATION_NOT_APPROVED"
        result = await gateway.run("rules.simulate", args, "simulation", claim, config)
        assert result["result"] == {"amount": 42}
        config.permissions.connection_ids = []
        with pytest.raises(DomainError) as denied:
            await gateway.run("rules.simulate", args, "simulation", claim, config)
        assert denied.value.code == "CONNECTION_SCOPE_FORBIDDEN"
        limited_actor = operator.model_copy(
            update={"permissions": operator.permissions - {Permission.DATA_READ}}
        )
        with pytest.raises(DomainError):
            await SimulationService(database, settings, runtime.policy_runner).execute(
                str(result["run_id"]), limited_actor
            )
        async with database.sessions() as session:
            children = (
                await session.scalars(
                    select(Run).where(Run.tenant_id == actor.tenant_id, Run.kind == "SIMULATION")
                )
            ).all()
            assert len(children) == 1
    finally:
        await runs.cancel(parent.uid, operator)
        await runtime.close()


@pytest.mark.parametrize(
    "query,error_code",
    [
        ("SELECT secret FROM orders", "DORIS_ACCESS_DENIED"),
        ("SELECT amount FROM private_table", "DORIS_ACCESS_DENIED"),
        ("SELECT * FROM orders", "DORIS_QUERY_REJECTED"),
    ],
)
async def test_agent_simulation_cannot_bypass_live_doris_columns_and_tables(
    core, query, error_code
):
    """即使操作已发布也要服从实时 Doris Grant；拒绝路径不连接外部数据源。"""
    from agent_platform.bootstrap.runtime import Runtime
    from agent_platform.modules.agents.models import AgentToolReceipt
    from agent_platform.modules.agents.schemas import (
        AgentConfig,
        ResourcePermissions,
        ScopedToolOptions,
    )
    from agent_platform.modules.agents.tools.rules import RuleToolGateway
    from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
    from agent_platform.modules.connections.doris_schemas import DorisBinding, DorisGrantCommand

    database, settings, actor = core
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == actor.internal_id)
            .values(kind="human", permissions=sorted(actor.permissions))
        )
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        registered = await connections.create(
            CreateConnectionCommand(
                name="只测拒绝前置校验",
                kind="doris",
                config=ConnectionConfig(host="127.0.0.1", port=1, database="risk", tls=False),
                credential=CredentialInput(username="not-used", password="not-used"),
            ),
            actor,
        )
        snapshot = await connections.snapshot(registered["id"], 1, actor)
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="Doris模拟授权", scenario=new_id()), actor
        )
        graph = {
            "connections": {"doris-alias": snapshot.model_dump(mode="json")},
            "operations": {
                "lookup": {
                    "connection_ref": "doris-alias",
                    "query": query,
                    "outputs": {"value": "rows.0.secret"},
                }
            },
            "graph": {
                "nodes": [
                    {"id": "data", "kind": "data", "config": {"operation_ref": "lookup"}},
                    {"id": "out", "kind": "output", "bindings": {"value": "nodes.data.value"}},
                ],
                "edges": [],
            },
        }
        graph = current_numeric_source_fixture(graph)
        baseline = await rules.create(policy.uid, CreateChangeCommand(bundle=graph), actor)
        revision = RevisionCommand(expected_revision=1)
        await rules.check(baseline.uid, revision, actor)
        await rules.submit_review(baseline.uid, revision, actor)
        await rules.approve(baseline.uid, revision, actor)
        await rules.publish(baseline.uid, PublishCommand(idempotency_key=new_id()), actor)
        change = await rules.create(
            policy.uid, CreateChangeCommand(bundle=graph, base_version=1), actor
        )
        policy_id, change_id = policy.uid, change.uid
    await DorisAuthorizer(database, settings).grant(
        snapshot.id,
        DorisGrantCommand(
            database="risk", tables={"orders": ["amount"]}, source_isolation="tenant_database"
        ),
        actor,
    )
    config = AgentConfig(
        tools=ScopedToolOptions(
            builtin=["rules.simulate"],
            doris_connections=[
                DorisBinding(
                    connection_id=snapshot.id, revision=1, database="risk", tables=["orders"]
                )
            ],
        ),
        permissions=ResourcePermissions(policy_ids=[policy_id], connection_ids=[snapshot.id]),
    )
    runs = RunService(database, settings)
    parent = await accepted_agent_run(core, config, scenario="agent.doris.scope")
    claim = await runs.claim(parent.uid, kind="AGENT")
    assert claim is not None
    runtime = Runtime(database, settings)
    try:
        with pytest.raises(DomainError) as denied:
            await RuleToolGateway(database, settings, runtime.policy_runner).run(
                "rules.simulate",
                {
                    "business_id": "validation-business",
                    "change_id": change_id,
                    "expected_revision": 1,
                    "inputs": {},
                },
                "simulation",
                claim,
                config,
            )
        assert denied.value.code == error_code
        async with database.sessions() as session:
            assert (
                await session.scalar(
                    select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id)
                )
                is None
            )
            assert (
                await session.scalars(
                    select(Run).where(Run.tenant_id == actor.tenant_id, Run.kind == "SIMULATION")
                )
            ).all() == []
    finally:
        await runs.cancel(parent.uid, actor)
        await runtime.close()
