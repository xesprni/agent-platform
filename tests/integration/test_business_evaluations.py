"""真实 MySQL 业务详情链路：多次评估、幂等、精确查询及公开字段权限。"""

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import human_access_token
from sqlalchemy import select, update
from test_core import core as core
from test_core import published

from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import Database, new_id, utcnow
from agent_platform.modules.identity.schemas import CreateIdentityCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.query import (
    BusinessEvaluationQuery,
    BusinessEvaluationReader,
    BusinessEvaluationSelection,
)
from agent_platform.modules.runs.schemas import (
    CompleteRunCommand,
    EvaluationCommand,
    GenericRunCommand,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def request(scenario: str, *, business_id: str = "Order-0007") -> EvaluationCommand:
    """显式合成订单编号；故意提供冲突 data 字段验证顶层权威值。"""
    return EvaluationCommand(
        request_id=new_id(),
        business_id=business_id,
        scenario=scenario,
        subject_id="person-1",
        event_time=datetime(2026, 10, 27, tzinfo=UTC),
        data={"amount": 10, "business_id": "untrusted-nested-value"},
    )


async def test_business_id_is_persistent_non_unique_and_part_of_idempotency(core) -> None:
    database, settings, actor = core
    policy, _ = await published(core)
    service = RunService(database, settings)
    command = request(policy.scenario)
    repeated = await asyncio.gather(*(service.submit(command, actor) for _ in range(3)))
    assert len({row.id for row in repeated}) == 1
    first = repeated[0]
    assert first.business_id == first.inputs["business_id"] == command.business_id
    assert first.inputs["data"]["business_id"] == "untrusted-nested-value"
    second = await service.submit(request(policy.scenario), actor)
    assert second.id != first.id and second.business_id == first.business_id
    with pytest.raises(DomainError) as conflict:
        await service.submit(command.model_copy(update={"business_id": "different-order"}), actor)
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    fresh_database = Database(settings)
    try:
        persisted = await RunService(fresh_database, settings).get(first.uid, actor)
        assert persisted.business_id == command.business_id
    finally:
        await fresh_database.close()


async def test_business_query_is_case_sensitive_scoped_and_keeps_latest_failure(core) -> None:
    database, settings, actor = core
    policy, _ = await published(core)
    service = RunService(database, settings)
    first = await service.submit(request(policy.scenario), actor)
    latest = await service.submit(request(policy.scenario), actor)
    await service.submit(request(policy.scenario, business_id="order-0007"), actor)
    # 模拟比正式记录更新，也不能成为业务系统的最新正式结论。
    await service.submit_generic(
        GenericRunCommand(
            kind="SIMULATION",
            request_id=new_id(),
            business_id=first.business_id,
            scenario=policy.scenario,
            payload={},
            snapshot=first.bundle,
        ),
        actor,
    )
    other_policy, _ = await published(core)
    await service.submit(request(other_policy.scenario), actor)
    foreign = await persisted_actor(database, ActorFixtureOptions(tenant_id=new_id(), permissions=actor.permissions))
    foreign_policy, _ = await published((database, settings, foreign))
    await service.submit(request(foreign_policy.scenario), foreign)
    async with database.sessions.begin() as session:
        await session.execute(
            update(Run)
            .where(Run.id == first.id)
            .values(status=RunStatus.SUCCEEDED, result={"decision": "allow"})
        )
        await session.execute(
            update(Run)
            .where(Run.id == latest.id)
            .values(status=RunStatus.FAILED, error={"code": "VALIDATION_FAILURE"})
        )
    read_only = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="business-summary-reader",
            kind="service",
            permissions=frozenset({Permission.READ}),
        ),
    )
    no_read = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id,
            username="business-summary-blocked",
            kind="service",
            permissions=frozenset(),
        ),
    )
    async with database.sessions() as session:
        reader = BusinessEvaluationReader(session)
        selection = BusinessEvaluationSelection(scenario=policy.scenario, business_id="Order-0007")
        result = await reader.latest(selection, read_only)
        assert result.id == latest.uid and result.status == RunStatus.FAILED
        assert "inputs" not in result.model_dump() and "trace" not in result.model_dump()
        page = await reader.list(
            BusinessEvaluationQuery(**selection.model_dump(), limit=1), read_only
        )
        older = await reader.list(
            BusinessEvaluationQuery(**selection.model_dump(), limit=1, offset=1), read_only
        )
        assert page.total == older.total == 2
        assert [page.items[0].id, older.items[0].id] == [latest.uid, first.uid]
        assert (
            await reader.list(
                BusinessEvaluationQuery(scenario=foreign_policy.scenario, business_id="Order-0007"),
                read_only,
            )
        ).total == 0
        with pytest.raises(DomainError) as missing:
            await reader.latest(
                BusinessEvaluationSelection(scenario=policy.scenario, business_id="missing"),
                read_only,
            )
        assert missing.value.status_code == 404
        with pytest.raises(DomainError) as forbidden:
            await reader.latest(selection, no_read)
        assert forbidden.value.code == "FORBIDDEN"


async def test_generic_requires_new_policy_id_without_changing_legacy_or_replay_inputs(
    core,
) -> None:
    database, settings, actor = core
    policy, _ = await published(core)
    source = await RunService(database, settings).submit(request(policy.scenario), actor)
    command = GenericRunCommand(
        kind="SIMULATION",
        request_id=new_id(),
        scenario="required",
        payload={},
        snapshot=source.bundle,
    )
    with pytest.raises(DomainError) as missing:
        await RunService(database, settings).submit_generic(command, actor)
    assert missing.value.code == "BUSINESS_ID_REQUIRED"
    replay_inputs = {"source_run_id": source.uid, "source_inputs": source.inputs}
    replay = await RunService(database, settings).submit_generic(
        GenericRunCommand(
            kind="REPLAY",
            request_id=new_id(),
            business_id=source.business_id,
            scenario="snapshot-replay",
            payload=replay_inputs,
            snapshot=source.bundle,
        ),
        actor,
    )
    assert replay.inputs == replay_inputs and "business_id" not in replay.inputs
    async with database.sessions.begin() as session:
        legacy = Run(
            tenant_id=actor.tenant_id,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            scenario=policy.scenario,
            request_id=new_id(),
            kind="RULE",
            business_id=None,
            input_digest="0" * 64,
            bundle_digest=source.bundle_digest,
            bundle=source.bundle,
            inputs={"original": True},
            permissions=sorted(actor.permissions),
            deadline=utcnow(),
            as_of_time=utcnow(),
            next_attempt_at=utcnow(),
        )
        session.add(legacy)
        await session.flush()
        legacy_id = legacy.uid
    loaded = await RunService(database, settings).get(legacy_id, actor)
    assert loaded.business_id is None and loaded.inputs == {"original": True}


async def test_http_latest_route_validation_and_sensitive_evidence_remain_separate(core, monkeypatch) -> None:
    database, settings, actor = core
    policy, _ = await published(core)
    key_admin = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id, username="business-key-admin", is_admin=True
        ),
    )
    async with database.sessions() as session:
        identities = IdentityService(session, settings)
        key = {"api_key": await human_access_token(database, settings, actor)}
        reader = await identities.create(
            CreateIdentityCommand(
                username="business-reader", kind="service", permissions={Permission.READ}
            ),
            key_admin,
        )
        read_key = await identities.issue_key(reader.id, key_admin)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        client.headers["Authorization"] = "Bearer " + str(key["api_key"])
        body = request(policy.scenario).model_dump(mode="json")
        absent = dict(body)
        absent.pop("business_id")
        assert (await client.post("/admin/platform/evaluations", json=absent)).status_code == 422
        accepted = await client.post("/admin/platform/evaluations", json=body)
        assert accepted.status_code == 202 and accepted.json()["business_id"] == "Order-0007"
        run_id = accepted.json()["id"]
        client.headers["Authorization"] = "Bearer " + str(read_key["api_key"])
        parameters = {"scenario": policy.scenario, "business_id": "Order-0007"}
        # 管理台只接受人工会话。先验证服务身份被拒，再对真实人工会话收窄权限测试证据边界。
        from agent_platform.modules.identity.schemas import HumanPermissions

        assert (await client.get("/admin/platform/evaluations/latest", params=parameters)).status_code == 403
        client.headers["Authorization"] = "Bearer " + str(key["api_key"])
        monkeypatch.setattr(HumanPermissions, "STANDARD", frozenset({Permission.READ}))
        latest = await client.get("/admin/platform/evaluations/latest", params=parameters)
        assert latest.status_code == 200 and latest.json()["id"] == run_id
        history = await client.get("/admin/platform/evaluations", params=parameters)
        assert history.status_code == 200 and history.json()["total"] == 1
        assert "bundle" not in latest.json() and "inputs" not in latest.json()
        assert (await client.get(f"/admin/platform/runs/{run_id}/trace")).status_code == 403
        assert (
            await client.get("/admin/platform/evaluations/latest", params={"scenario": policy.scenario})
        ).status_code == 422
        assert (
            await client.get("/admin/platform/evaluations", params={**parameters, "limit": 101})
        ).status_code == 422
        assert (
            await client.get(
                "/admin/platform/evaluations/latest", params={**parameters, "business_id": "missing"}
            )
        ).status_code == 404
        general = await client.get(
            "/admin/platform/runs", params={"business_id": "Order-0007", "policy_id": policy.uid}
        )
        assert general.status_code == 200 and general.json()["total"] == 1
    async with database.sessions() as session:
        assert (
            await session.scalar(select(Run).where(Run.uid == run_id))
        ).business_id == "Order-0007"


async def test_workflow_trace_links_fixed_input_nodes_and_result_to_one_run(core) -> None:
    database, settings, actor = core
    policy, _ = await published(core)
    command = request(policy.scenario)
    token = await human_access_token(database, settings, actor)
    service = RunService(database, settings)
    run = await service.submit(command, actor, origin=RunOrigin(kind=RunSourceKind.HTTP))
    run_id = run.uid
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + token},
        ) as client,
    ):
        trace = await client.get(f"/admin/platform/runs/{run_id}/trace")
        assert trace.status_code == 200
        workflow = trace.json()["workflow"]
        assert workflow["input"]["data"] == command.data
        assert workflow["source_kind"] == "HTTP"
        assert workflow["attempt"] == 0
        assert workflow["unrecorded_nodes"]
        assert trace.json()["trace"] == []

        claim = await service.claim(run_id)
        assert claim is not None
        plan = PolicyCompiler().compile_snapshot(claim.bundle, claim.bundle_digest)
        outcome = await PolicyRunner().evaluate(
            plan, claim.inputs, claim.context, DbSnapshotStore(database, claim)
        )
        await service.complete(
            claim,
            CompleteRunCommand(
                result=outcome.result, trace=outcome.trace, bundle_digest=outcome.bundle_digest
            ),
        )
        completed = await client.get(f"/admin/platform/runs/{run_id}/trace")
        assert completed.status_code == 200
        evidence = completed.json()
        assert evidence["run_id"] == run_id
        assert evidence["status"] == "SUCCEEDED"
        assert evidence["workflow"]["unrecorded_nodes"] == []
        assert evidence["workflow"]["attempt"] == 1
        assert [node["node_id"] for node in evidence["trace"]] == ["feature", "result"]
        assert evidence["trace"][-1]["output"] == outcome.result
