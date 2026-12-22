"""隔离MySQL验证发布映射、固定触发器Schema、Worker执行与逐策略拒绝证据。"""

import asyncio
import json
from copy import deepcopy

import pytest
from sqlalchemy import func, select
from test_kafka_triggers import capture, record, trigger_command
from test_kafka_triggers import trigger_context as trigger_context

from agent_platform.adapters.kafka.models import InboxStatus
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.kafka_triggers.input_schemas import (
    KafkaInputPreviewCommand,
    KafkaInputSourcePageQuery,
    KafkaInputSourceQuery,
)
from agent_platform.modules.kafka_triggers.input_sources import KafkaInputSourceService
from agent_platform.modules.kafka_triggers.models import KafkaMessageRoute, KafkaRouteAttempt
from agent_platform.modules.kafka_triggers.reader import KafkaRouteReader
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.schemas import (
    SetKafkaTriggerEnabledCommand,
    UpdateKafkaTriggerCommand,
)
from agent_platform.modules.kafka_triggers.service import KafkaTriggerService
from agent_platform.modules.messages.schemas import MessageQuery
from agent_platform.modules.policies.kafka_input_contracts import KafkaInputEntry
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


def source_schema():
    return {
        "type": "object",
        "properties": {
            "eventId": {"type": "string"},
            "orderId": {"type": "string"},
            "userId": {"type": "string"},
            "time": {"type": "string", "format": "date-time"},
            "amount": {"type": "number"},
            "alternate": {"type": "number"},
        },
        "required": ["eventId", "orderId", "userId", "time", "amount"],
    }


def sample():
    return {
        "eventId": new_id(),
        "orderId": "ORDER-001",
        "userId": "USER-001",
        "time": "2026-11-02T10:00:00+08:00",
        "amount": 321,
        "alternate": 654,
    }


def entry(trigger):
    return KafkaInputEntry(
        trigger_id=trigger.id,
        source_revision=trigger.revision,
        source_schema=source_schema(),
        source_schema_digest=digest(source_schema()),
        request={
            "request_id": "/eventId",
            "business_id": "/orderId",
            "subject_id": "/userId",
            "event_time": "/time",
        },
        data={"score": "/amount"},
    )


async def candidate_for(database, settings, actor, policy, mapping, *, base_version=1):
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        candidate = await rules.create(
            policy.uid,
            CreateChangeCommand(
                base_version=base_version,
                bundle={
                    "schema_version": 2,
                    "kafka_inputs": {
                        "schema_version": 1,
                        "entries": [mapping.model_dump(mode="json")],
                    },
                    "input_schema": {
                        "type": "object",
                        "properties": {"score": {"type": "number"}},
                        "required": ["score"],
                    },
                    "graph": {
                        "nodes": [
                            {
                                "id": "out",
                                "kind": "output",
                                "bindings": {
                                    "score": "request.score",
                                    "business_id": "request.business_id",
                                },
                            }
                        ]
                    },
                },
            ),
            actor,
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(candidate.uid, revision, actor)
        assert candidate.check_report["passed"], candidate.check_report
        await rules.submit_review(candidate.uid, revision, actor)
        await rules.approve(candidate.uid, revision, actor)
        return candidate.uid


async def setup_mapping(context):
    database, settings, actor, connection_id, policy, _, _ = context
    triggers = KafkaTriggerService(database, settings)
    command = trigger_command(connection_id, policy.uid, enabled=False).model_copy(
        update={"message_schema": source_schema()}
    )
    trigger = await triggers.create(command, actor)
    mapping = entry(trigger)
    candidate_id = await candidate_for(database, settings, actor, policy, mapping)
    async with database.sessions() as session:
        await RuleService(session, settings).publish(
            candidate_id, PublishCommand(idempotency_key=new_id()), actor
        )
    trigger = await triggers.set_enabled(
        trigger.id,
        SetKafkaTriggerEnabledCommand(expected_revision=trigger.revision, enabled=True),
        actor,
    )
    return trigger, mapping, candidate_id


async def route_for(database, actor, message_id):
    from agent_platform.adapters.kafka.models import KafkaInbox

    async with database.sessions() as session:
        return await session.scalar(
            select(KafkaMessageRoute)
            .join(KafkaInbox, KafkaInbox.id == KafkaMessageRoute.message_id)
            .where(KafkaInbox.uid == message_id, KafkaMessageRoute.tenant_id == actor.tenant_id)
        )


async def test_mapping_runs_real_worker_and_deduplicates_source_and_request(trigger_context):
    database, settings, actor, *_ = trigger_context
    trigger, _, _ = await setup_mapping(trigger_context)
    payload = sample()
    raw = record(value=json.dumps(payload).encode())
    accepted = await capture(database, settings, trigger.subscription_id, raw)
    await KafkaRouteService(database, settings).tick()
    route = await route_for(database, actor, accepted.message_id)
    assert route.status == InboxStatus.ACCEPTED
    async with database.sessions() as session:
        run = await session.get(Run, route.run_id)
    assert run.policy_version == 2
    assert run.inputs["score"] == 321 and run.inputs["data"] == {"score": 321}
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(run.uid)
    finally:
        await runtime.close()
    final = await RunService(database, settings).get(run.uid, actor)
    assert final.status == RunStatus.SUCCEEDED, final.error
    assert final.result == {"score": 321, "business_id": "ORDER-001"}
    repeated = await capture(database, settings, trigger.subscription_id, raw)
    assert repeated.message_id == accepted.message_id
    second = await capture(
        database,
        settings,
        trigger.subscription_id,
        record(offset=1, value=json.dumps(payload).encode()),
    )
    await KafkaRouteService(database, settings).tick()
    assert (await route_for(database, actor, second.message_id)).run_id == route.run_id
    attempts = await KafkaRouteReader(database).attempts(
        accepted.message_id, route.uid, MessageQuery(), actor
    )
    assert attempts.items[0].input_evidence.policy_version == 2
    assert attempts.items[0].input_evidence.trigger_revision == trigger.revision
    restricted = actor.model_copy(
        update={"permissions": actor.permissions - {Permission.DATA_READ}}
    )
    hidden = await KafkaRouteReader(database).attempts(
        accepted.message_id, route.uid, MessageQuery(), restricted
    )
    assert hidden.items[0].input_evidence is None


async def test_received_message_uses_fixed_schema_not_later_trigger_schema(trigger_context):
    database, settings, actor, *_ = trigger_context
    trigger, _, _ = await setup_mapping(trigger_context)
    payload = json.dumps(sample()).encode()
    before = await capture(database, settings, trigger.subscription_id, record(value=payload))
    changed = source_schema()
    changed["properties"]["amount"] = {"type": "string"}
    await KafkaTriggerService(database, settings).update(
        trigger.id,
        UpdateKafkaTriggerCommand(expected_revision=trigger.revision, message_schema=changed),
        actor,
    )
    after = await capture(
        database, settings, trigger.subscription_id, record(offset=1, value=payload)
    )
    await KafkaRouteService(database, settings).tick()
    assert (await route_for(database, actor, before.message_id)).status == InboxStatus.ACCEPTED
    rejected = await route_for(database, actor, after.message_id)
    assert rejected.status == InboxStatus.REJECTED
    assert rejected.error_code == "KAFKA_SCHEMA_MISMATCH"
    attempts = await KafkaRouteReader(database).attempts(
        after.message_id, rejected.uid, MessageQuery(), actor
    )
    assert attempts.items[0].input_evidence.diagnostics[0].source_pointer == "/amount"
    assert "321" not in attempts.model_dump_json()


async def test_sources_preview_rejects_forged_snapshot_and_has_no_run_side_effect(trigger_context):
    database, settings, actor, *_ = trigger_context
    trigger, mapping, candidate_id = await setup_mapping(trigger_context)
    async with database.sessions() as session:
        service = KafkaInputSourceService(session, settings)
        page = await service.list(KafkaInputSourcePageQuery(change_id=candidate_id), actor)
        assert page.items[0].trigger_id == trigger.id
        detail = await service.get(
            KafkaInputSourceQuery(
                change_id=candidate_id, trigger_id=trigger.id, revision=mapping.source_revision
            ),
            actor,
        )
        assert any(field.pointer == "/amount" for field in detail.fields)
        count = await session.scalar(
            select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
        )
        preview = await service.preview(
            candidate_id, KafkaInputPreviewCommand(mapping=mapping, sample=sample()), actor
        )
        assert preview.execution_status == "NOT_RUN" and preview.inputs["score"] == 321
        bad = sample() | {"amount": "secret-value"}
        failure = await service.preview(
            candidate_id, KafkaInputPreviewCommand(mapping=mapping, sample=bad), actor
        )
        assert not failure.valid and "secret-value" not in failure.model_dump_json()
        boundary = await service.preview(
            candidate_id,
            KafkaInputPreviewCommand(
                mapping=mapping,
                sample=sample(),
                input_schema={
                    "type": "object",
                    "properties": {"score": {"type": "number", "maximum": 100}},
                },
            ),
            actor,
        )
        assert boundary.diagnostics[0].source_pointer == "/amount"
        assert boundary.diagnostics[0].target_field == "score"
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == actor.tenant_id)
            )
            == count
        )
        forged = mapping.model_copy(update={"source_schema_digest": "0" * 64})
        with pytest.raises(DomainError, match="快照"):
            await service.preview(
                candidate_id, KafkaInputPreviewCommand(mapping=forged, sample=sample()), actor
            )


async def test_source_schema_patch_null_and_cas_preserve_historical_revision(trigger_context):
    database, settings, actor, *_ = trigger_context
    trigger, mapping, candidate_id = await setup_mapping(trigger_context)
    service = KafkaTriggerService(database, settings)
    updated = await service.update(
        trigger.id,
        UpdateKafkaTriggerCommand(expected_revision=trigger.revision, message_schema=None),
        actor,
    )
    assert updated.message_schema is None
    with pytest.raises(DomainError) as conflict:
        await service.update(
            trigger.id,
            UpdateKafkaTriggerCommand(expected_revision=trigger.revision, name="stale"),
            actor,
        )
    assert conflict.value.code == "REVISION_CONFLICT"
    async with database.sessions() as session:
        source = await KafkaInputSourceService(session, settings).get(
            KafkaInputSourceQuery(
                change_id=candidate_id, trigger_id=trigger.id, revision=mapping.source_revision
            ),
            actor,
        )
        assert source.message_schema == source_schema()


async def test_concurrent_publication_cannot_mix_mapping_and_run_version(
    trigger_context, monkeypatch
):
    database, settings, actor, _, policy, *_ = trigger_context
    trigger, mapping, _ = await setup_mapping(trigger_context)
    next_mapping = mapping.model_copy(update={"data": {"score": "/alternate"}})
    next_candidate = await candidate_for(
        database, settings, actor, policy, next_mapping, base_version=2
    )
    captured = await capture(
        database, settings, trigger.subscription_id, record(value=json.dumps(sample()).encode())
    )
    route = await route_for(database, actor, captured.message_id)
    mapped = asyncio.Event()
    release = asyncio.Event()
    original = RunService._persist_evaluation

    async def pause(service, session, snapshot, identity):
        mapped.set()
        await release.wait()
        return await original(service, session, snapshot, identity)

    monkeypatch.setattr(RunService, "_persist_evaluation", pause)
    accepting = asyncio.create_task(
        KafkaRouteService(database, settings).process(route.id, actor.tenant_id)
    )
    await asyncio.wait_for(mapped.wait(), timeout=5)

    async def publish():
        async with database.sessions() as session:
            return await RuleService(session, settings).publish(
                next_candidate, PublishCommand(idempotency_key=new_id()), actor
            )

    publishing = asyncio.create_task(publish())
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(accepting, publishing)
    stored = await route_for(database, actor, captured.message_id)
    async with database.sessions() as session:
        run = await session.get(Run, stored.run_id)
        evidence = await session.scalar(
            select(KafkaRouteAttempt).where(KafkaRouteAttempt.route_id == stored.id)
        )
        assert run.policy_version == 2 and run.inputs["score"] == 321
        assert evidence.input_evidence["policy_version"] == run.policy_version
        assert evidence.input_evidence["bundle_digest"] == run.bundle_digest


async def test_two_message_shapes_map_to_one_published_policy(trigger_context):
    database, settings, actor, connection_id, policy, *_ = trigger_context
    first, _, original_candidate = await setup_mapping(trigger_context)
    nested_schema = {
        "type": "object",
        "properties": {"body": source_schema()},
        "required": ["body"],
    }
    triggers = KafkaTriggerService(database, settings)
    second = await triggers.create(
        trigger_command(connection_id, policy.uid, enabled=False).model_copy(
            update={"topic": "nested-topic", "message_schema": nested_schema}
        ),
        actor,
    )
    nested_mapping = entry(second).model_copy(update={
        "source_schema": nested_schema,
        "source_schema_digest": digest(nested_schema),
        "request": entry(second).request.model_copy(update={
            key: f"/body{pointer}"
            for key, pointer in entry(second).request.model_dump().items()
        }),
        "data": {"score": "/body/alternate"},
    })
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        source = await rules.get(original_candidate, actor)
        bundle = deepcopy(source.bundle)
        bundle["kafka_inputs"]["entries"].append(nested_mapping.model_dump(mode="json"))
        candidate = await rules.create(
            policy.uid, CreateChangeCommand(base_version=2, bundle=bundle), actor
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(candidate.uid, revision, actor)
        assert candidate.check_report["passed"], candidate.check_report
        await rules.submit_review(candidate.uid, revision, actor)
        await rules.approve(candidate.uid, revision, actor)
        await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
    second = await triggers.set_enabled(
        second.id,
        SetKafkaTriggerEnabledCommand(expected_revision=second.revision, enabled=True),
        actor,
    )
    flat = await capture(
        database, settings, first.subscription_id, record(value=json.dumps(sample()).encode())
    )
    nested = await capture(
        database, settings, second.subscription_id,
        record(topic="nested-topic", value=json.dumps({"body": sample()}).encode()),
    )
    await KafkaRouteService(database, settings).tick()
    runtime = Runtime(database, settings)
    try:
        for receipt, expected in ((flat, 321), (nested, 654)):
            route = await route_for(database, actor, receipt.message_id)
            assert route.status == InboxStatus.ACCEPTED
            async with database.sessions() as session:
                run = await session.get(Run, route.run_id)
                assert run.policy_id == policy.id and run.policy_version == 3
            await WorkerExecutor(database, settings, runtime).execute(run.uid)
            result = await RunService(database, settings).get(run.uid, actor)
            assert result.status == RunStatus.SUCCEEDED, result.error
            assert result.result == {"business_id": "ORDER-001", "score": expected}
    finally:
        await runtime.close()
