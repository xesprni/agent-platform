"""真实 MySQL 验证灰度发布、线上幂等、并发调量及 Kafka 选版后的输入映射。"""

import asyncio
import json

import httpx
import pytest
from sqlalchemy import select
from test_application_open_api import application_qa as application_qa
from test_application_open_api import bearer, business, registered
from test_kafka_input_mapping import candidate_for, entry, route_for, sample, source_schema
from test_kafka_triggers import capture, record, trigger_command
from test_schema_identity import identity_core as identity_core
from test_schema_identity import sample_bundle

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor, get_metrics
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CheckCommand,
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.kafka_triggers.models import KafkaRouteAttempt
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.schemas import SetKafkaTriggerEnabledCommand
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.policies.traffic import (
    RolloutAction,
    StartRolloutCommand,
    UpdateRolloutCommand,
    subject_bucket,
)
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest
from agent_platform.shared.observability.registry import NullMetrics

pytestmark = pytest.mark.integration


async def approved(rules, policy_id, base_version, actor):
    bundle = sample_bundle()
    bundle["graph"]["nodes"][0]["id"] = f"out_{base_version or 0}"
    change = await rules.create(
        policy_id, CreateChangeCommand(bundle=bundle, base_version=base_version), actor
    )
    revision = RevisionCommand(expected_revision=change.revision)
    await rules.check(change.uid, CheckCommand(expected_revision=change.revision), actor)
    await rules.submit_review(change.uid, revision, actor)
    await rules.approve(change.uid, revision, actor)
    return change.uid


def subject_in(tenant, policy, version, low, high):
    return next(
        str(i)
        for i in range(10000)
        if low <= subject_bucket(tenant, policy, version, str(i)) < high
    )


async def test_external_application_uses_same_subject_cohort(application_qa):
    _, settings, client, admin, uid = application_qa
    policy_path = f"/admin/riskcenter/policies/{uid}"
    policy = (await client.get(policy_path, headers=admin)).json()
    change = (
        await client.post(
            f"{policy_path}/changes",
            headers=admin,
            json={
                "base_version": 1,
                "bundle": sample_bundle(),
            },
        )
    ).json()
    change_path = f"/admin/riskcenter/changes/{change['id']}"
    for step in ("check", "submit-review", "approve"):
        response = await client.post(
            f"{change_path}/{step}", headers=admin, json={"expected_revision": 1}
        )
        assert response.is_success, response.text
    start = await client.post(
        f"{change_path}/rollout",
        headers=admin,
        json={
            "expected_revision": 1,
            "idempotency_key": new_id(),
            "basis_points": 5000,
        },
    )
    assert start.is_success, start.text
    _, credential = await registered(application_qa)
    headers = await bearer(application_qa, credential)
    body = {**business(), "subject_id": subject_in(settings.bootstrap_tenant_id, uid, 2, 0, 5000)}
    external = await client.post(
        f"/rpc-api/riskcenter/policies/{uid}/evaluations", headers=headers, json=body
    )
    assert external.status_code == 202, external.text
    internal = await client.post(
        "/admin/riskcenter/risk/evaluations",
        headers=admin,
        json={**body, "scenario": policy["scenario"]},
    )
    evidence = await client.get(
        f"/admin/riskcenter/runs/{external.json()['run_id']}", headers=admin
    )
    assert internal.json()["policy_version"] == evidence.json()["policy_version"] == 2
    assert internal.json()["rollout"] == evidence.json()["rollout"]
    assert "rollout" not in external.json()


@pytest.mark.parametrize("finish", ["promote", "stop"])
async def test_rollout_end_to_end(identity_core, finish):
    db, settings, actor = identity_core
    async with db.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="流量灰度", scenario=new_id()), actor
        )
        uid, scenario = policy.uid, policy.scenario
        first = await approved(rules, uid, None, actor)
        start_body = {"expected_revision": 1, "basis_points": 2500, "idempotency_key": new_id()}
        with pytest.raises(DomainError, match="首次发布"):
            await rules.start_rollout(first, StartRolloutCommand(**start_body), actor)
        await session.rollback()
        await rules.publish(first, PublishCommand(idempotency_key=new_id()), actor)
        second = await approved(rules, uid, 1, actor)
    app = create_app(settings)
    app.state.database = db
    app.dependency_overrides[get_actor] = lambda: actor
    app.dependency_overrides[get_metrics] = NullMetrics
    base = "/admin/riskcenter"
    start_url, manage = f"{base}/changes/{second}/rollout", f"{base}/policies/{uid}/rollout"
    evaluation = f"{base}/risk/evaluations"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1"
    ) as client:
        assert (await client.get(manage)).json() is None
        assert (
            await client.post(start_url, json={**start_body, "basis_points": 10000})
        ).status_code == 422
        started = await asyncio.gather(*(client.post(start_url, json=start_body) for _ in range(2)))
        assert all(r.status_code == 200 for r in started), [r.text for r in started]
        receipt = started[0].json()
        assert receipt == started[1].json() and receipt["version"] == 2
        assert (
            await client.post(start_url, json={**start_body, "basis_points": 100})
        ).status_code == 409
        assert (
            await client.post(
                f"{base}/changes/{second}/publish", json={"idempotency_key": new_id()}
            )
        ).status_code == 409
        policy = (await client.get(f"{base}/policies/{uid}")).json()
        assert policy["rollout_active"] and policy["active_version"] == 1
        payload = {
            "request_id": new_id(),
            "scenario": scenario,
            "business_id": "0001",
            "subject_id": subject_in(actor.tenant_id, uid, 2, 0, 2500),
            "event_time": "2026-12-01T00:00:00Z",
            "data": {"decision": "通过"},
        }
        selected = (await client.post(evaluation, json=payload)).json()
        assert (
            selected["policy_version"] == 2 and selected["rollout"]["revision_id"] == receipt["id"]
        )
        middle = {
            **payload,
            "request_id": new_id(),
            "subject_id": subject_in(actor.tenant_id, uid, 2, 2500, 7000),
        }
        stable = (await client.post(evaluation, json=middle)).json()
        assert stable["policy_version"] == 1
        adjust = {
            "action": "adjust",
            "basis_points": 7000,
            "expected_revision_id": receipt["id"],
            "idempotency_key": new_id(),
            "reason": "扩大灰度范围",
        }
        collision = await asyncio.gather(
            client.post(manage, json=adjust),
            client.post(manage, json={**adjust, "idempotency_key": new_id()}),
        )
        assert sorted(r.status_code for r in collision) == [200, 409]
        revision = next(r.json()["id"] for r in collision if r.status_code == 200)
        moved = (await client.post(evaluation, json={**middle, "request_id": new_id()})).json()
        assert (
            moved["policy_version"] == 2
            and moved["rollout"]["bucket"] == stable["rollout"]["bucket"]
        )
        assert (await client.post(evaluation, json=middle)).json() == stable
        assert (await client.post(evaluation, json={**middle, "data": {}})).status_code == 409
        end = {
            "action": finish,
            "expected_revision_id": revision,
            "reason": "完成本轮验证",
            "idempotency_key": new_id(),
        }
        result = await client.post(manage, json=end)
        assert (
            result.status_code == 200
            and (await client.post(manage, json=end)).json() == result.json()
        )
        assert (await client.post(start_url, json=start_body)).json() == receipt
        fresh = (await client.post(evaluation, json={**payload, "request_id": new_id()})).json()
        assert (
            fresh["policy_version"] == (2 if finish == "promote" else 1)
            and fresh["rollout"] is None
        )
        assert (await client.post(evaluation, json=payload)).json()["id"] == selected["id"]
        history = await client.get(evaluation, params={"scenario": scenario, "business_id": "0001"})
        assert history.status_code == 200 and history.json()["total"] == 4
        runtime = Runtime(db, settings)
        try:
            await WorkerExecutor(db, settings, runtime).execute(selected["id"])
        finally:
            await runtime.close()
        completed = (await client.get(f"{base}/runs/{selected['id']}")).json()
        assert completed["status"] == "SUCCEEDED" and completed["rollout"] == selected["rollout"]
        assert completed["policy_version"] == 2 and completed["result"]["decision"] == "通过"
        overview = (await client.get(manage)).json()
        assert overview["action"] == finish
        assert (overview["candidate"]["accepted"], overview["stable"]["accepted"]) == (2, 1)
        fixed_schedule = await client.post(
            f"{base}/schedules",
            json={
                "name": "固定版本",
                "target_kind": "RULE_EVALUATION",
                "schedule_type": "interval",
                "interval_seconds": 60,
                "enabled": False,
                "version_mode": "fixed",
                "parameters": {"policy_id": uid, "policy_version": 2, "business_id": "0001"},
            },
        )
        if finish == "promote":
            assert fixed_schedule.is_success, fixed_schedule.text
        else:
            assert fixed_schedule.status_code == 409
            assert fixed_schedule.json()["error"]["code"] == "ROLLOUT_VERSION_NOT_PROMOTED"
        if finish == "stop":
            rollback = await client.post(
                f"{base}/policies/{uid}/rollback",
                json={
                    "expected_version": 1,
                    "target_version": 2,
                    "reason": "测试历史边界",
                    "idempotency_key": new_id(),
                },
            )
            assert rollback.status_code == 409
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(
            update={"permissions": frozenset({"read"})}
        )
        assert (await client.post(manage, json=end)).status_code == 403
        app.dependency_overrides[get_actor] = lambda: actor.model_copy(
            update={"tenant_id": "other"}
        )
        assert (await client.get(manage)).status_code == 404


async def test_mapped_kafka_message_uses_selected_version_and_original_receipt(identity_core):
    db, settings, actor = identity_core
    async with db.sessions() as session:
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="消息灰度", scenario=new_id()), actor
        )
        connection = await ConnectionService(session, settings).create(
            CreateConnectionCommand(
                name="消息来源",
                kind="kafka",
                config=ConnectionConfig(kafka_bootstrap_servers=["127.0.0.1:29092"]),
            ),
            actor,
        )
    triggers = KafkaTriggerService(db, settings)
    trigger = await triggers.create(
        trigger_command(connection["id"], policy.uid, enabled=False).model_copy(
            update={"message_schema": source_schema()}
        ),
        actor,
    )
    mapping = entry(trigger)
    first = await candidate_for(db, settings, actor, policy, mapping, base_version=None)
    async with db.sessions() as session:
        await RuleService(session, settings).publish(
            first, PublishCommand(idempotency_key=new_id()), actor
        )
    incompatible = await candidate_for(
        db,
        settings,
        actor,
        policy,
        mapping.model_copy(
            update={"request": mapping.request.model_copy(update={"subject_id": "/orderId"})}
        ),
    )
    async with db.sessions() as session:
        with pytest.raises(DomainError) as failure:
            await RuleService(session, settings).start_rollout(
                incompatible,
                StartRolloutCommand(
                    expected_revision=1, basis_points=5000, idempotency_key=new_id()
                ),
                actor,
            )
        assert failure.value.code == "ROLLOUT_KAFKA_MAPPING_CONFLICT"
    second = await candidate_for(
        db, settings, actor, policy, mapping.model_copy(update={"data": {"score": "/alternate"}})
    )
    async with db.sessions() as session:
        receipt = await RuleService(session, settings).start_rollout(
            second,
            StartRolloutCommand(expected_revision=1, basis_points=5000, idempotency_key=new_id()),
            actor,
        )
    trigger = await triggers.set_enabled(
        trigger.id,
        SetKafkaTriggerEnabledCommand(expected_revision=trigger.revision, enabled=True),
        actor,
    )
    message = sample()
    message["userId"] = subject_in(actor.tenant_id, policy.uid, 2, 0, 5000)

    async def receive(offset):
        accepted = await capture(
            db,
            settings,
            trigger.subscription_id,
            record(offset, value=json.dumps(message).encode()),
        )
        route = await route_for(db, actor, accepted.message_id)
        await KafkaRouteService(db, settings).process(route.id, actor.tenant_id)
        return await route_for(db, actor, accepted.message_id)

    initial = await receive(0)
    async with db.sessions() as session:
        run = await session.get(Run, initial.run_id)
        assert run.policy_version == 2 and run.inputs["score"] == message["alternate"]
        assert run.rollout_decision["revision_id"] == receipt.uid
        await RuleService(session, settings).update_rollout(
            policy.uid,
            UpdateRolloutCommand(
                action=RolloutAction.STOP,
                expected_revision_id=receipt.uid,
                reason="结束验证",
                idempotency_key=new_id(),
            ),
            actor,
        )
    repeated = await receive(1)
    assert initial.run_id == repeated.run_id
    async with db.sessions() as session:
        attempts = list(
            await session.scalars(
                select(KafkaRouteAttempt).where(
                    KafkaRouteAttempt.route_id.in_((initial.id, repeated.id))
                )
            )
        )
        assert len(attempts) == 2
        assert all(row.input_evidence["policy_version"] == 2 for row in attempts)
        assert (
            attempts[0].input_evidence["mapping_digest"]
            == attempts[1].input_evidence["mapping_digest"]
        )
    message["userId"] = ""
    rejected = await receive(2)
    async with db.sessions() as session:
        attempt = await session.scalar(
            select(KafkaRouteAttempt).where(KafkaRouteAttempt.route_id == rejected.id)
        )
        assert rejected.run_id is None and attempt.input_evidence["policy_version"] == 1
        assert attempt.input_evidence["mapping_digest"] == digest(mapping.model_dump(mode="json"))
