"""公开评估 trace 别名复用原路由：真实身份、MySQL 租户与私有运行隔离。"""

from collections.abc import AsyncIterator

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from pydantic import SecretStr
from runtime_fixtures import human_access_token
from sqlalchemy import update
from test_core import bundle as current_policy_fixture
from test_core import candidate, evaluation
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, database_now, new_id
from agent_platform.modules.changes.models import Change
from agent_platform.modules.changes.schemas import PublishCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor, CreateIdentityCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run, RunAttempt
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture
async def trace_context() -> AsyncIterator[
    tuple[Database, Settings, dict[str, tuple[Actor, SecretStr]]]
]:
    """独立随机租户/真实 API key，不使用依赖覆盖绕过权限加载。"""
    settings = Settings().model_copy(update={"bootstrap_tenant_id": new_id()})
    database = Database(settings)
    admin = await persisted_actor(
        database,
        ActorFixtureOptions(
            uid=new_id(), tenant_id=settings.bootstrap_tenant_id, username="admin", is_admin=True
        ),
    )
    identities: dict[str, tuple[Actor, SecretStr]] = {}
    async with database.sessions() as session:
        service = IdentityService(session, settings)
        for name, permissions in {
            "owner": {Permission.READ, Permission.DATA_READ, Permission.EXECUTE},
            "peer": {Permission.READ, Permission.DATA_READ},
            "reader": {Permission.READ},
            "data_only": {Permission.DATA_READ},
            "foreign": {Permission.READ, Permission.DATA_READ, Permission.EXECUTE},
        }.items():
            tenant_admin = admin
            if name == "foreign":
                tenant_admin = await persisted_actor(
                    database,
                    ActorFixtureOptions(tenant_id=new_id(), username="admin", is_admin=True),
                )
            actor = await service.create(
                CreateIdentityCommand(username=name, kind="service", permissions=permissions),
                tenant_admin,
            )
            key = await service.issue_key(actor.id, tenant_admin)
            identities[name] = (actor, SecretStr(str(key["api_key"])))
    try:
        yield database, settings, identities
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("kind", "mode", "peer_status"),
    [
        ("SIMULATION", "ONLINE", 200),
        ("AGENT", "CHAT", 404),
        ("SIMULATION", "AGENT_SIMULATION", 404),
        ("REPLAY", "AGENT_REPLAY", 404),
    ],
)
async def test_trace_alias_keeps_data_tenant_and_agent_boundaries(
    trace_context, kind, mode, peer_status
):
    database, settings, identities = trace_context
    command = GenericRunCommand(
        business_id="validation-business" if kind in {"RULE", "SIMULATION", "REPLAY"} else None,
        kind=kind,
        mode=mode,
        request_id=new_id(),
        scenario="trace.alias",
        payload={},
        snapshot={} if kind == "AGENT" else {"schema_version": 2},
    )
    run = await RunService(database, settings).submit_generic(command, identities["owner"][0])
    foreign_actor = identities["foreign"][0]
    foreign_settings = settings.model_copy(update={"bootstrap_tenant_id": foreign_actor.tenant_id})
    foreign_run = await RunService(database, foreign_settings).submit_generic(
        command.model_copy(update={"request_id": new_id()}), foreign_actor
    )
    evidence = [{"node_id": "source", "output": {"private_value": 7}}]
    async with database.sessions.begin() as session:
        await session.execute(update(Run).where(Run.id == run.id).values(trace=evidence))
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        for name, expected_status in {
            "owner": 200,
            "peer": peer_status,
            "reader": 403,
            "data_only": 403,
            "foreign": 401,
        }.items():
            client.headers["Authorization"] = "Bearer " + identities[name][1].get_secret_value()
            original = await client.get(f"/admin/riskcenter/runs/{run.uid}/trace")
            alias = await client.get(f"/admin/riskcenter/risk/evaluations/{run.uid}/trace")
            assert original.status_code == alias.status_code == expected_status
            history = await client.get(f"/admin/riskcenter/runs/{run.uid}/attempts")
            assert history.status_code == expected_status
            graph_response = await client.get(f"/admin/riskcenter/runs/{run.uid}/graph")
            assert graph_response.status_code == expected_status
            if expected_status == 200:
                assert graph_response.json()["graph"] is None
            if expected_status == 200:
                assert original.json() == alias.json()
                assert alias.json()["trace"] == evidence
                assert alias.json()["run_id"] == run.uid
            else:
                assert original.json()["error"] == alias.json()["error"]
                assert "private_value" not in alias.text
        # 外租户凭据在认证层被拒绝，同部署凭据读取外租户资源仍必须返回404。
        client.headers["Authorization"] = "Bearer " + identities["owner"][1].get_secret_value()
        for suffix in ("trace", "attempts", "graph"):
            assert (await client.get(f"/admin/riskcenter/runs/{foreign_run.uid}/{suffix}")).status_code == 404
        assert (
            await client.get(f"/admin/riskcenter/risk/evaluations/{foreign_run.uid}/trace")
        ).status_code == 404
        client.headers.clear()
        assert (await client.get(f"/admin/riskcenter/risk/evaluations/{run.uid}/trace")).status_code == 401


async def test_attempt_history_is_paginated_and_old_environment_remains_unknown(trace_context):
    database, settings, identities = trace_context
    runs = RunService(database, settings)
    row = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="SIMULATION",
            request_id=new_id(),
            scenario="attempt.pagination",
            payload={},
            snapshot=current_policy_fixture(),
        ),
        identities["owner"][0],
    )
    first = await runs.claim(row.uid, kind="SIMULATION")
    assert first is not None
    # 模拟迁移前已存在的 attempt，不能从当前进程推测其历史环境。
    async with database.sessions.begin() as session:
        await session.execute(
            update(RunAttempt).where(RunAttempt.run_id == row.id).values(environment=None)
        )
    await runs.fail(first, DomainError("SOURCE_UNAVAILABLE", "测试临时错误"), retryable=True)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run).where(Run.id == row.id).values(next_attempt_at=await database_now(session))
        )
    second = await runs.claim(row.uid, kind="SIMULATION")
    assert second is not None
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + identities["owner"][1].get_secret_value()},
        ) as client,
    ):
        latest = await client.get(f"/admin/riskcenter/runs/{row.uid}/attempts?limit=1")
        older = await client.get(f"/admin/riskcenter/runs/{row.uid}/attempts?limit=1&offset=1")
        assert latest.status_code == older.status_code == 200
        assert latest.json()["total"] == older.json()["total"] == 2
        assert latest.json()["items"][0]["attempt"] == 2
        assert latest.json()["items"][0]["environment"]["bundle_digest"] == second.bundle_digest
        assert older.json()["items"][0]["environment"] is None
        assert older.json()["items"][0]["failure_evidence"]["error"]["code"] == "SOURCE_UNAVAILABLE"
        assert "token" not in latest.text
        assert (await client.get(f"/admin/riskcenter/runs/{row.uid}/attempts?limit=1001")).status_code == 422


@pytest.mark.parametrize("kind", ["SIMULATION", "REPLAY", "AGENT", "SCHEDULE"])
async def test_run_graph_is_fixed_and_does_not_expose_other_snapshot_fields(trace_context, kind):
    database, settings, identities = trace_context
    async with database.sessions.begin() as session:
        policy = Policy(
            tenant_id=identities["owner"][0].tenant_id,
            name="固定图验证策略",
            scenario=new_id(),
        )
        session.add(policy)
        await session.flush()
        policy_id = policy.uid
    fixed_graph = {"nodes": [{"id": "original", "kind": "output"}], "edges": []}
    snapshot = {"graph": fixed_graph, "config": {"private": "not-a-graph"}}
    if kind in {"SIMULATION", "REPLAY"}:
        snapshot["schema_version"] = 2
    async with database.sessions.begin() as session:
        candidate = Change(tenant_id=identities["owner"][0].tenant_id, policy_id=policy.id, created_by=identities["owner"][0].internal_id, revision=3, bundle=snapshot, content_digest=digest(snapshot))
        session.add(candidate)
        await session.flush()
    run = await RunService(database, settings).submit_generic(
        GenericRunCommand(
            business_id="validation-business" if kind in {"RULE", "SIMULATION", "REPLAY"} else None,
            kind=kind,
            request_id=new_id(),
            scenario="graph.evidence",
            payload={},
            snapshot=snapshot,
            policy_id=policy_id,
            policy_version=7,
            candidate_change_id=candidate.uid,
            candidate_revision=3,
        ),
        identities["owner"][0],
    )
    snapshot["graph"] = {"nodes": [{"id": "later-draft"}]}
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + identities["owner"][1].get_secret_value()},
        ) as client,
    ):
        response = await client.get(f"/admin/riskcenter/runs/{run.uid}/graph")
    assert response.status_code == 200
    result = response.json()
    assert result["graph"] == (fixed_graph if kind in {"RULE", "SIMULATION", "REPLAY"} else None)
    assert result["bundle_digest"] == run.bundle_digest
    assert result["policy_version"] == 7
    assert result["candidate_revision"] == 3
    assert "config" not in result
    assert "not-a-graph" not in response.text


async def test_published_run_graph_does_not_follow_later_publication(core):
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor, value=1)
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        await rules.publish(change_id, PublishCommand(idempotency_key=new_id()), actor)
        policy = await rules.get_policy(policy_id, actor)
        key = {"api_key": await human_access_token(database, settings, actor)}
    row = await RunService(database, settings).submit(evaluation(policy.scenario), actor)
    _, later = await candidate(
        database, settings, actor, policy_id=policy_id, base_version=1, value=2
    )
    async with database.sessions() as session:
        await RuleService(session, settings).publish(
            later, PublishCommand(idempotency_key=new_id()), actor
        )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + str(key["api_key"])},
        ) as client,
    ):
        response = await client.get(f"/admin/riskcenter/runs/{row.uid}/graph")
    assert response.status_code == 200
    assert response.json()["graph"] == row.bundle["graph"]
    assert response.json()["graph"]["nodes"][0]["config"]["expressions"]["score"] == "1"
    assert response.json()["policy_version"] == 1
    assert response.json()["bundle_digest"] == row.bundle_digest
