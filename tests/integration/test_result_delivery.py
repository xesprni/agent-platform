"""真实MySQL/Redis/Kafka验证结果投递、重复恢复及逐次事实，使用独立随机租户。"""

import asyncio
import hashlib
import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from redis.asyncio import Redis
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, with_loader_criteria

from agent_platform.adapters.delivery.sinks import (
    MySQLResultSink,
    RedisResultSink,
    SinkRequest,
    SinkUncertain,
)
from agent_platform.adapters.delivery.target_model import PolicyResult
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware, database_now, new_id, utcnow
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.mapping import freeze_redis
from agent_platform.modules.deliveries.models import ResultDelivery
from agent_platform.modules.deliveries.schemas import DeliveryQuery, RetryDeliveryCommand
from agent_platform.modules.deliveries.service import DeliveryOutcome, DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.output_contracts import OutputValue, RedisOutput, ResultOutput
from agent_platform.modules.policies.schemas import ConnectionConfig
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import (
    CompleteRunCommand,
    EvaluationCommand,
    GenericRunCommand,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import ClassifiedExecutionError, FailureOrigin
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


def redis_request(data_type="list", *, key=None, expires=None):
    config = RedisOutput(
        data_type=data_type,
        key_template=key or "test-output:" + new_id(),
        value=OutputValue(path="result.value"),
        fields={"field-{source.id}": OutputValue(path="result.value")}
        if data_type in {"hash", "stream"}
        else {},
        score=OutputValue(path="result.score") if data_type == "zset" else None,
    )
    output = ResultOutput(id="redis", kind="redis", connection_ref="redis", redis=config)
    payload = {
        "event_id": "test:" + new_id(),
        "run_id": new_id(),
        "tenant_id": "test",
        "policy_id": new_id(),
        "policy_version": 1,
        "request_id": new_id(),
        "execution_status": "SUCCEEDED",
        "completed_at": datetime.now(UTC).isoformat(),
        "result": {"value": "review", "score": 9},
    }
    command = freeze_redis(
        config, {"source": {"id": "customer"}, "result": payload["result"], "event": payload}
    )
    return SinkRequest(
        delivery_id=new_id(),
        tenant_id="test",
        event_id=payload["event_id"],
        payload=payload,
        payload_digest=digest({"payload": payload, "redis_command": command}),
        output=output,
        redis_command=command,
        expires_at=expires or utcnow() + timedelta(minutes=5),
    )


@pytest.fixture
async def redis_client():
    client = Redis.from_url(Settings().redis_url)
    yield client
    await client.aclose()


@pytest.mark.parametrize("kind", ["string", "hash", "list", "set", "zset", "stream"])
async def test_real_redis_six_types_ack_loss_deduplicates(redis_client, kind):
    request = redis_request(kind)
    sink, resource = RedisResultSink(), PoolResource(redis=redis_client)
    first = await sink.send(request, resource)
    second = await sink.send(request, resource)
    assert first == second
    key = request.redis_command["key"]
    assert await redis_client.type(key) == kind.encode()
    if kind == "string":
        assert await redis_client.get(key) == b"review"
    elif kind == "hash":
        assert await redis_client.hgetall(key) == {b"field-customer": b"review"}
    elif kind == "list":
        assert await redis_client.lrange(key, 0, -1) == [b"review"]
    elif kind == "set":
        assert await redis_client.smembers(key) == {b"review"}
    elif kind == "zset":
        assert await redis_client.zrange(key, 0, -1, withscores=True) == [(b"review", 9.0)]
    else:
        assert await redis_client.xlen(key) == 1
    assert (
        abs(await redis_client.pexpiretime(key) - int(aware(request.expires_at).timestamp() * 1000))
        < 5
    )


async def test_redis_wrongtype_and_reserved_marker_do_not_write(redis_client):
    request = redis_request("list")
    key = request.redis_command["key"]
    await redis_client.set(key, "untouched")
    marker = (
        "__ap_delivery:"
        + hashlib.sha256(f"{request.tenant_id}:{request.delivery_id}".encode()).hexdigest()
    )
    with pytest.raises(DomainError) as failed:
        await RedisResultSink().send(request, PoolResource(redis=redis_client))
    assert failed.value.code == "REDIS_TYPE_MISMATCH"
    assert await redis_client.get(key) == b"untouched" and not await redis_client.exists(marker)
    await redis_client.delete(key)
    await redis_client.set(marker, "foreign")
    with pytest.raises(DomainError) as conflict:
        await RedisResultSink().send(request, PoolResource(redis=redis_client))
    assert conflict.value.code == "OUTPUT_EVENT_CONFLICT"
    assert not await redis_client.exists(key)


async def test_redis_script_error_after_append_preserves_unknown_no_reappend(
    redis_client, monkeypatch
):
    from agent_platform.adapters.delivery import sinks

    original = sinks.REDIS_DELIVERY_SCRIPT
    broken = original.replace(
        "local complete = redis.pcall('HSET',marker,'state','DONE','receipt',receipt)",
        "local complete = redis.pcall('INVALID_COMMAND',marker)",
    )
    request = redis_request()
    monkeypatch.setattr(sinks, "REDIS_DELIVERY_SCRIPT", broken)
    with pytest.raises(SinkUncertain):
        await RedisResultSink().send(request, PoolResource(redis=redis_client))
    monkeypatch.setattr(sinks, "REDIS_DELIVERY_SCRIPT", original)
    with pytest.raises(SinkUncertain):
        await RedisResultSink().send(request, PoolResource(redis=redis_client))
    assert await redis_client.lrange(request.redis_command["key"], 0, -1) == [b"review"]


async def test_redis_string_new_event_shortens_ttl_but_retry_never_extends(redis_client):
    first = redis_request("string")
    await RedisResultSink().send(first, PoolResource(redis=redis_client))
    second = redis_request(
        "string", key=first.redis_command["key"], expires=utcnow() + timedelta(seconds=30)
    )
    await RedisResultSink().send(second, PoolResource(redis=redis_client))
    expiration = await redis_client.pexpiretime(second.redis_command["key"])
    assert abs(expiration - int(aware(second.expires_at).timestamp() * 1000)) < 5
    await RedisResultSink().send(second, PoolResource(redis=redis_client))
    assert await redis_client.pexpiretime(second.redis_command["key"]) == expiration
    expired = replace(second, expires_at=utcnow() - timedelta(seconds=1), delivery_id=new_id())
    with pytest.raises(DomainError) as denied:
        await RedisResultSink().send(expired, PoolResource(redis=redis_client))
    assert denied.value.code == "OUTPUT_EXPIRED"


@pytest.fixture
async def delivery_context():
    settings = Settings()
    database = Database(settings)
    identity = Identity(
        uid=new_id(),
        tenant_id="delivery-" + new_id(),
        username="delivery-test",
        permissions=sorted(Permission),
        kind="human",
        enabled=True,
    )
    async with database.sessions.begin() as session:
        session.add(identity)
        await session.flush()
    actor = Actor(
        id=identity.uid,
        internal_id=identity.id,
        tenant_id=identity.tenant_id,
        username=identity.username,
        permissions=frozenset(identity.permissions),
    )

    class ScopedSession(Session):
        pass

    class ScopedAsyncSession(AsyncSession):
        sync_session_class = ScopedSession

    def scope(execute_state):
        if execute_state.is_select:
            execute_state.statement = execute_state.statement.options(
                with_loader_criteria(
                    ResultDelivery,
                    ResultDelivery.tenant_id == actor.tenant_id,
                    include_aliases=True,
                )
            )

    event.listen(ScopedSession, "do_orm_execute", scope)
    database.sessions = async_sessionmaker(
        database.engine, class_=ScopedAsyncSession, expire_on_commit=False
    )
    runtime = Runtime(database, settings)
    try:
        yield database, settings, actor, runtime
    finally:
        event.remove(ScopedSession, "do_orm_execute", scope)
        await runtime.close()
        await database.close()


async def publish_run(
    context, *, kafka_topic=None, extra_output=None, complete=True, fallback_result=None
):
    database, settings, actor, _ = context
    redis_url = make_url(settings.redis_url)
    async with database.sessions() as session:
        connections = ConnectionService(session, settings)
        redis = await connections.create(
            CreateConnectionCommand(
                name="redis",
                kind="redis",
                config=ConnectionConfig(
                    host=redis_url.host,
                    port=redis_url.port or 6379,
                    redis_database=int(redis_url.database or "0"),
                    tls=False,
                ),
            ),
            actor,
        )
        snapshots = {
            "redis": (await connections.snapshot(redis["id"], 1, actor)).model_dump(mode="json"),
        }
        outputs = [
            ResultOutput(
                id="redis",
                kind="redis",
                connection_ref="redis",
                redis=RedisOutput(
                    data_type="list",
                    key_template="test-run:{source.customer}:{event.run_id}",
                    value=OutputValue(path="result.score"),
                ),
            ),
            ResultOutput(id="mysql", kind="mysql"),
        ]
        if kafka_topic:
            kafka = await connections.create(
                CreateConnectionCommand(
                    name="kafka",
                    kind="kafka",
                    config=ConnectionConfig(
                        kafka_bootstrap_servers=os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(","),
                        tls=False,
                    ),
                ),
                actor,
            )
            snapshots["kafka"] = (await connections.snapshot(kafka["id"], 1, actor)).model_dump(
                mode="json"
            )
            outputs.append(
                ResultOutput(id="kafka", kind="kafka", connection_ref="kafka", topic=kafka_topic)
            )
        if extra_output:
            outputs.append(extra_output)
        rules = RuleService(session, settings)
        policy = await rules.create_policy(
            CreatePolicyCommand(name="结果验证", scenario=new_id()), actor
        )
        candidate = await rules.create(
            policy.uid,
            CreateChangeCommand(
                bundle={
                    "schema_version": 2,
                    "graph": {
                        "nodes": [
                            {"id": "out", "kind": "output", "bindings": {"score": "request.score"}}
                        ],
                        "edges": [],
                    },
                    "connections": snapshots,
                    "outputs": [item.model_dump(mode="json") for item in outputs],
                    **(
                        {"fallback": {"result": fallback_result}}
                        if fallback_result is not None
                        else {}
                    ),
                }
            ),
            actor,
        )
        revision = RevisionCommand(expected_revision=1)
        await rules.check(candidate.uid, revision, actor)
        await rules.submit_review(candidate.uid, revision, actor)
        await rules.approve(candidate.uid, revision, actor)
        await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), actor)
    runs = RunService(database, settings)
    row = await runs.submit(
        EvaluationCommand(
            business_id="validation-business",
            request_id=new_id(),
            scenario=policy.scenario,
            subject_id="customer",
            event_time=datetime.now(UTC),
            data={"score": 90, "customer": "c1"},
        ),
        actor,
    )
    if not complete:
        return row
    claim = await runs.claim(row.uid)
    assert claim is not None
    await runs.complete(
        claim, CompleteRunCommand(result={"score": 90}, trace=[], bundle_digest=claim.bundle_digest)
    )
    return row


async def test_real_mysql_redis_intent_mapping_isolated_and_retry_receipt(
    delivery_context, redis_client
):
    database, settings, actor, runtime = delivery_context
    bad = ResultOutput(
        id="bad-map",
        kind="redis",
        connection_ref="redis",
        redis=RedisOutput(key_template="missing:{result.absent}"),
    )
    run = await publish_run(delivery_context, extra_output=bad)
    service = DeliveryService(database)
    page = await service.list(DeliveryQuery(run_id=run.uid), actor)
    assert page["total"] == 3
    assert (
        next(item for item in page["items"] if item["output_id"] == "bad-map")["status"] == "FAILED"
    )
    assert (await RunService(database, settings).get(run.uid, actor)).status == "SUCCEEDED"
    assert all("payload" not in item and "redis_command" not in item for item in page["items"])
    worker = DeliveryWorker(service, runtime.pools)
    for _ in range(5):
        await worker.once()
    rows = (await service.list(DeliveryQuery(run_id=run.uid), actor))["items"]
    assert [item["status"] for item in rows if item["output_id"] != "bad-map"] == ["SENT", "SENT"]
    redis_row = next(item for item in rows if item["output_id"] == "redis")
    detail = await service.get(redis_row["id"], actor)
    assert detail.payload["business_id"] == run.business_id == "validation-business"
    assert await redis_client.lrange(detail.redis_command["key"], 0, -1) == [b"90"]
    attempts = await service.attempts(detail.id, actor)
    assert attempts["total"] == 1 and attempts["items"][0].status == "SENT"
    with pytest.raises(DomainError):
        await service.get(detail.id, actor.model_copy(update={"tenant_id": "foreign"}))
    # 模拟MySQL确认丢失后仅平台回执未完成，真实目标已保存；补投复用同事件。
    mysql_row = next(item for item in rows if item["output_id"] == "mysql")
    async with database.sessions.begin() as session:
        await session.execute(
            update(ResultDelivery)
            .where(ResultDelivery.uid == mysql_row["id"])
            .values(status="FAILED", error_code="TEST_ACK_LOST")
        )
    command = RetryDeliveryCommand(idempotency_key=new_id(), reason="验证确认丢失")
    first = await service.retry(mysql_row["id"], command, actor)
    again = await service.retry(mysql_row["id"], command, actor)
    assert first == again
    assert await worker.once()
    assert (await service.get(mysql_row["id"], actor)).status == "SENT"
    mysql_detail = await service.get(mysql_row["id"], actor)
    conflicting = SinkRequest(
        delivery_id=mysql_detail.id,
        tenant_id=actor.tenant_id,
        event_id=mysql_detail.event_id,
        payload={**mysql_detail.payload, "result": {"score": 0}},
        payload_digest=digest({"test": "same-event-different-content"}),
        output=ResultOutput.model_validate(mysql_detail.target["output"]),
        redis_command=None,
        expires_at=None,
    )
    with pytest.raises(DomainError) as conflict:
        await MySQLResultSink(database.sessions).send(conflicting)
    assert conflict.value.code == "OUTPUT_EVENT_CONFLICT"
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(PolicyResult).where(PolicyResult.run_id == run.uid)
            )
            == 1
        )
        stored = await session.scalar(select(PolicyResult).where(PolicyResult.run_id == run.uid))
        assert stored.payload == mysql_detail.payload
        assert stored.payload_digest == mysql_detail.payload_digest
        assert isinstance(stored.id, int) and isinstance(stored.uid, str)
        mysql_attempts = await service.attempts(mysql_detail.id, actor)
        assert mysql_attempts["items"][0].receipt["result_id"] == stored.uid
        assert stored.run_id == run.uid
        assert stored.policy_id == mysql_detail.policy_id


@pytest.mark.skipif(not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="需要真实Kafka")
async def test_real_three_targets_kafka_delivery(delivery_context):
    broker = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    admin = AIOKafkaAdminClient(bootstrap_servers=broker)
    topic = "test-result-" + new_id()
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    consumer = AIOKafkaConsumer(
        topic, bootstrap_servers=broker, group_id=new_id(), auto_offset_reset="earliest"
    )
    await consumer.start()
    try:
        run = await publish_run(delivery_context, kafka_topic=topic)
        database, _, actor, runtime = delivery_context
        service = DeliveryService(database)
        worker = DeliveryWorker(service, runtime.pools)
        for _ in range(5):
            await worker.once()
        rows = (await service.list(DeliveryQuery(run_id=run.uid), actor))["items"]
        assert len(rows) == 3 and all(item["status"] == "SENT" for item in rows)
        async with asyncio.timeout(15):
            message = await consumer.getone()
        assert message.key.decode() == run.uid
        assert f'"event_id":"risk-result:{run.uid}"'.encode() in message.value
        assert b'"inputs"' not in message.value
    finally:
        await consumer.stop()
        await admin.delete_topics([topic])
        await admin.close()


async def test_terminal_and_intents_rollback_together(delivery_context, monkeypatch):
    """在意图flush后故障，运行终态和所有目标意图都回滚。"""
    database, settings, actor, _ = delivery_context
    row = await publish_run(delivery_context, complete=False)
    runs = RunService(database, settings)
    claim = await runs.claim(row.uid)
    original = RunService._terminal

    async def interrupted(self, session, run, status, now, **kwargs):
        await original(self, session, run, status, now, **kwargs)
        await session.flush()
        raise RuntimeError("injected-platform-transaction-failure")

    monkeypatch.setattr(RunService, "_terminal", interrupted)
    with pytest.raises(RuntimeError):
        await runs.complete(
            claim,
            CompleteRunCommand(result={"score": 90}, trace=[], bundle_digest=claim.bundle_digest),
        )
    assert (await runs.get(row.uid, actor)).status == "RUNNING"
    assert (await DeliveryService(database).list(DeliveryQuery(run_id=row.uid), actor))[
        "total"
    ] == 0
    monkeypatch.setattr(RunService, "_terminal", original)
    await runs.complete(
        claim, CompleteRunCommand(result={"score": 90}, trace=[], bundle_digest=claim.bundle_digest)
    )
    assert (await DeliveryService(database).list(DeliveryQuery(run_id=row.uid), actor))[
        "total"
    ] == 2


async def test_source_status_filters_and_replay_never_stage_outputs(delivery_context):
    """相同发布包按可信来源和终态筛选，带输出配置的回放仍不能产生外发意图。"""
    database, settings, actor, _ = delivery_context
    filtered = ResultOutput(
        id="kafka-failure-only",
        kind="redis",
        connection_ref="redis",
        redis=RedisOutput(),
        sources=["KAFKA"],
        statuses=["FAILED"],
    )
    first = await publish_run(delivery_context, extra_output=filtered)
    deliveries = DeliveryService(database)
    runs = RunService(database, settings)
    assert (await deliveries.list(DeliveryQuery(run_id=first.uid), actor))["total"] == 2
    failed = await runs.submit(
        EvaluationCommand(
            business_id="validation-business",
            request_id=new_id(),
            scenario=first.scenario,
            subject_id="customer",
            event_time=datetime.now(UTC),
            data={"score": 90, "customer": "c1"},
        ),
        actor,
        origin=RunOrigin(kind=RunSourceKind.KAFKA),
    )
    claim = await runs.claim(failed.uid)
    assert claim is not None
    await runs.fail(claim, DomainError("EXPECTED_TEST_FAILURE", "测试永久失败"))
    page = await deliveries.list(DeliveryQuery(run_id=failed.uid), actor)
    assert page["total"] == 3
    target = next(item for item in page["items"] if item["output_id"] == filtered.id)
    assert target["status"] == "PENDING"
    detail = await deliveries.get(target["id"], actor)
    assert detail.payload["source_kind"] == "KAFKA"
    assert detail.payload["execution_status"] == "FAILED"
    async with database.sessions() as session:
        policy_uid = await session.scalar(select(Policy.uid).where(Policy.id == first.policy_id))
    replay = await runs.submit_generic(
        GenericRunCommand(
            business_id="validation-business",
            kind="REPLAY",
            mode="SNAPSHOT_REPLAY",
            request_id=new_id(),
            scenario="snapshot-replay",
            snapshot=first.bundle,
            payload={"source_run_id": first.uid},
            policy_id=policy_uid,
            policy_version=first.policy_version,
        ),
        actor,
    )
    replay_claim = await runs.claim(replay.uid, kind="REPLAY")
    assert replay_claim is not None
    await runs.complete(
        replay_claim,
        CompleteRunCommand(
            result={"score": 90}, trace=[], bundle_digest=replay_claim.bundle_digest
        ),
    )
    assert (await deliveries.list(DeliveryQuery(run_id=replay.uid), actor))["total"] == 0


async def test_stale_claim_unknown_reservation_and_expiry(delivery_context):
    database, _, actor, _ = delivery_context
    row = await publish_run(delivery_context)
    service = DeliveryService(database)
    old = await service.claim()
    assert old is not None
    async with database.sessions.begin() as session:
        await session.execute(
            update(ResultDelivery)
            .where(ResultDelivery.run_id == row.id, ResultDelivery.id != old.id)
            .values(status="FAILED", error_code="TEST_ISOLATED")
        )
        await session.execute(
            update(ResultDelivery)
            .where(ResultDelivery.id == old.id)
            .values(lease_until=utcnow() - timedelta(seconds=1))
        )
    current = await service.claim()
    assert current is not None and current.id == old.id and current.attempt == old.attempt + 1
    assert not await service.finish(old, DeliveryOutcome(receipt={"late": True}))
    assert await service.finish(
        current, DeliveryOutcome(error_code="REDIS_WRITE_UNKNOWN", uncertain=True)
    )
    assert await service.claim() is None
    with pytest.raises(DomainError) as unknown:
        await service.retry(
            old.request.delivery_id,
            RetryDeliveryCommand(idempotency_key=new_id(), reason="检查未知不能重复追加"),
            actor,
        )
    assert unknown.value.code == "DELIVERY_RECONCILIATION_REQUIRED"
    async with database.sessions.begin() as session:
        now = await database_now(session)
        await session.execute(
            update(ResultDelivery)
            .where(ResultDelivery.id == old.id)
            .values(
                status="PENDING",
                error_code=None,
                expires_at=now - timedelta(seconds=1),
                next_attempt_at=now,
            )
        )
    assert await service.claim() is None
    assert (await service.get(old.request.delivery_id, actor)).status == "EXPIRED"
    with pytest.raises(DomainError) as expired:
        await service.retry(
            old.request.delivery_id,
            RetryDeliveryCommand(idempotency_key=new_id(), reason="检查过期"),
            actor,
        )
    assert expired.value.code == "DELIVERY_NOT_RETRYABLE"


async def test_same_database_mysql_concurrent_dedup_and_tenant_isolation(delivery_context):
    """同库会话并发写入同一事件时只保留一行，不复用其他租户结果。"""
    database, _, actor, _ = delivery_context
    request = replace(
        redis_request(),
        tenant_id=actor.tenant_id,
        output=ResultOutput(id="local", kind="mysql"),
        redis_command=None,
        expires_at=None,
    )
    sink = MySQLResultSink(database.sessions)
    first, repeated = await asyncio.gather(sink.send(request), sink.send(request))
    assert first == repeated
    other_tenant = replace(request, tenant_id="other-" + new_id())
    other = await sink.send(other_tenant)
    assert other["result_id"] != first["result_id"]
    async with database.sessions() as session:
        rows = list(
            await session.scalars(
                select(PolicyResult).where(PolicyResult.event_id == request.event_id)
            )
        )
        assert len(rows) == 2
        assert {row.tenant_id for row in rows} == {actor.tenant_id, other_tenant.tenant_id}
        assert all(row.payload == request.payload for row in rows)


@pytest.mark.parametrize(
    "original_status,expected_status", [("PENDING", "FAILED"), ("UNKNOWN", "UNKNOWN")]
)
async def test_legacy_mysql_target_never_reroutes_or_rewrites_history(
    delivery_context, original_status, expected_status
):
    """旧外部投递停止恢复并保留固定证据，未知事实不能伪装成确定失败。"""
    from copy import deepcopy

    database, _, actor, runtime = delivery_context
    run = await publish_run(delivery_context)
    async with database.sessions.begin() as session:
        row = await session.scalar(
            select(ResultDelivery).where(
                ResultDelivery.run_id == run.id, ResultDelivery.kind == "mysql"
            )
        )
        legacy_target = deepcopy(row.target)
        legacy_target["output"]["connection_ref"] = "historical-external"
        legacy_target["connection"] = {"id": "historical-connection"}
        row.target = legacy_target
        row.status = original_status
        row.error_code = "OUTPUT_CONFIRMATION_UNKNOWN" if original_status == "UNKNOWN" else None
        original_payload = deepcopy(row.payload)
        original_digest = row.payload_digest
        identifier = row.uid
    service = DeliveryService(database)
    worker = DeliveryWorker(service, runtime.pools)
    for _ in range(3):
        await worker.once()
    stored = await service.get(identifier, actor)
    assert stored.status == expected_status
    assert stored.error_code == "MYSQL_OUTPUT_LEGACY_TARGET"
    assert stored.target == legacy_target
    assert stored.payload == original_payload
    assert stored.payload_digest == original_digest
    with pytest.raises(DomainError) as denied:
        await service.retry(
            identifier, RetryDeliveryCommand(idempotency_key=new_id(), reason="历史目标验证"), actor
        )
    assert denied.value.code == "MYSQL_OUTPUT_LEGACY_TARGET"
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(PolicyResult).where(PolicyResult.run_id == run.uid)
            )
            == 0
        )


@pytest.mark.skipif(not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="需要真实Kafka")
async def test_accepted_legacy_mysql_run_finishes_and_preserves_other_outputs(delivery_context):
    """旧版本已接受的运行可以提交终态，旧 MySQL 失败事实不阻断其他输出。"""
    from copy import deepcopy

    from agent_platform.modules.runs.models import Run

    database, settings, actor, runtime = delivery_context
    admin = AIOKafkaAdminClient(bootstrap_servers=os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(","))
    topic = "test-legacy-result-" + new_id()
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    try:
        accepted = await publish_run(delivery_context, kafka_topic=topic, complete=False)
        # 仅在专属随机租户中合成部署前已接受的历史快照，不修改发布版本或其他运行。
        async with database.sessions.begin() as session:
            row = await session.get(Run, accepted.id)
            legacy_bundle = deepcopy(row.bundle)
            legacy_output = next(
                item for item in legacy_bundle["outputs"] if item["kind"] == "mysql"
            )
            legacy_output["connection_ref"] = "historical-external"
            legacy_connection = {
                "id": new_id(),
                "revision": 1,
                "kind": "sql",
                "config": {
                    "host": "historical.invalid",
                    "port": 3306,
                    "database": "historical_results",
                },
            }
            legacy_bundle["connections"]["historical-external"] = legacy_connection
            legacy_digest = digest(legacy_bundle)
            row.bundle = legacy_bundle
            row.bundle_digest = legacy_digest
        runs = RunService(database, settings)
        claim = await runs.claim(accepted.uid)
        assert claim is not None
        await runs.complete(
            claim,
            CompleteRunCommand(result={"score": 90}, trace=[], bundle_digest=claim.bundle_digest),
        )
        assert (await runs.get(accepted.uid, actor)).status == "SUCCEEDED"
        async with database.sessions() as session:
            persisted_run = await session.get(Run, accepted.id)
            assert persisted_run.bundle == legacy_bundle
            assert persisted_run.bundle_digest == legacy_digest
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(PolicyResult)
                    .where(PolicyResult.run_id == accepted.uid)
                )
                == 0
            )
        deliveries = DeliveryService(database)
        worker = DeliveryWorker(deliveries, runtime.pools)
        for _ in range(4):
            await worker.once()
        rows = (await deliveries.list(DeliveryQuery(run_id=accepted.uid), actor))["items"]
        assert len(rows) == 3
        legacy = next(item for item in rows if item["kind"] == "mysql")
        assert legacy["status"] == "FAILED"
        assert legacy["error_code"] == "MYSQL_OUTPUT_LEGACY_TARGET"
        assert all(item["status"] == "SENT" for item in rows if item["kind"] != "mysql")
        detail = await deliveries.get(legacy["id"], actor)
        assert detail.target == {"output": legacy_output, "connection": legacy_connection}
        assert detail.payload["bundle_digest"] == legacy_digest
        assert detail.attempt == 0
    finally:
        await admin.delete_topics([topic])
        await admin.close()


@pytest.mark.skipif(not os.getenv("AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"), reason="需要真实Kafka")
@pytest.mark.parametrize("terminal_status", ["FAILED", "TIMED_OUT"])
async def test_fallback_reaches_three_real_targets_with_failure_evidence(
    delivery_context, redis_client, terminal_status
):
    """真实三目标消费兜底，同时保留失败；固定意图重发不重算配置。"""
    database, settings, actor, runtime = delivery_context
    broker = os.environ["AGENT_PLATFORM_TEST_KAFKA_BOOTSTRAP"].split(",")
    admin = AIOKafkaAdminClient(bootstrap_servers=broker)
    topic = "test-fallback-" + new_id()
    await admin.start()
    await admin.create_topics([NewTopic(topic, 1, 1)])
    consumer = AIOKafkaConsumer(
        topic, bootstrap_servers=broker, group_id=new_id(), auto_offset_reset="earliest"
    )
    await consumer.start()
    try:
        filtered = ResultOutput(id="success-only", kind="mysql", statuses=["SUCCEEDED"])
        row = await publish_run(
            delivery_context,
            kafka_topic=topic,
            extra_output=filtered,
            complete=False,
            fallback_result={"score": 17},
        )
        runs = RunService(database, settings)
        claim = await runs.claim(row.uid)
        assert claim is not None
        if terminal_status == "TIMED_OUT":
            async with database.sessions.begin() as session:
                await session.execute(
                    update(Run)
                    .where(Run.id == row.id, Run.tenant_id == actor.tenant_id)
                    .values(deadline=utcnow() - timedelta(seconds=1))
                )
            await runs.expire_owned(claim)
        else:
            await runs.fail(
                claim,
                ClassifiedExecutionError(
                    DomainError("RULE_EVALUATION_ERROR", "合成规则错误"), FailureOrigin.EXECUTION
                ),
            )
        finished = await runs.get(row.uid, actor)
        assert finished.status == terminal_status
        assert finished.result is None and finished.fallback_result == {"score": 17}
        service = DeliveryService(database)
        staged = (await service.list(DeliveryQuery(run_id=row.uid), actor))["items"]
        assert len(staged) == 3
        assert all(item["output_id"] != "success-only" for item in staged)
        details = {item["kind"]: await service.get(item["id"], actor) for item in staged}
        for detail in details.values():
            assert detail.payload["schema_version"] == 2
            assert detail.payload["result"] == {"score": 17}
            assert detail.payload["result_source"] == "FALLBACK"
            assert detail.payload["execution_result"] is None
            assert detail.payload["execution_status"] == terminal_status
            assert detail.payload["error"] == finished.error
        redis_detail = details["redis"]
        assert redis_detail.redis_command is not None
        key = redis_detail.redis_command["key"]
        assert redis_detail.redis_command["value"] == "17"
        worker = DeliveryWorker(service, runtime.pools)
        for _ in range(3):
            await worker.once()
        delivered = (await service.list(DeliveryQuery(run_id=row.uid), actor))["items"]
        assert all(item["status"] == "SENT" for item in delivered)
        async with asyncio.timeout(15):
            message = await consumer.getone()
        assert json.loads(message.value) == details["kafka"].payload
        assert await redis_client.lrange(key, 0, -1) == [b"17"]
        async with database.sessions() as session:
            result = await session.scalar(
                select(PolicyResult).where(
                    PolicyResult.tenant_id == actor.tenant_id, PolicyResult.run_id == row.uid
                )
            )
            assert result is not None
            assert result.payload == details["mysql"].payload
            assert result.execution_status == terminal_status
        request = SinkRequest(
            delivery_id=redis_detail.id,
            tenant_id=actor.tenant_id,
            event_id=redis_detail.event_id,
            payload=redis_detail.payload,
            payload_digest=redis_detail.payload_digest,
            output=ResultOutput.model_validate(redis_detail.target["output"]),
            redis_command=redis_detail.redis_command,
            expires_at=redis_detail.expires_at,
        )
        await RedisResultSink().send(request, PoolResource(redis=redis_client))
        assert await redis_client.lrange(key, 0, -1) == [b"17"]
    finally:
        await consumer.stop()
        await admin.delete_topics([topic])
        await admin.close()


async def test_fallback_and_intent_rollback_as_one_terminal_fact(delivery_context, monkeypatch):
    """意图 flush 后异常不得留下终态或兜底，再次合法终结只生成一组意图。"""
    database, settings, actor, _ = delivery_context
    row = await publish_run(delivery_context, complete=False, fallback_result={"score": 17})
    runs = RunService(database, settings)
    claim = await runs.claim(row.uid)
    assert claim is not None
    original = RunService._terminal

    async def interrupted(self, session, run, status, now, **kwargs):
        await original(self, session, run, status, now, **kwargs)
        await session.flush()
        raise RuntimeError("synthetic-terminal-write-failure")

    error = ClassifiedExecutionError(
        DomainError("RULE_EVALUATION_ERROR", "合成规则错误"), FailureOrigin.EXECUTION
    )
    monkeypatch.setattr(RunService, "_terminal", interrupted)
    with pytest.raises(RuntimeError):
        await runs.fail(claim, error)
    unchanged = await runs.get(row.uid, actor)
    assert unchanged.status == "RUNNING" and unchanged.fallback_result is None
    service = DeliveryService(database)
    assert (await service.list(DeliveryQuery(run_id=row.uid), actor))["total"] == 0
    monkeypatch.setattr(RunService, "_terminal", original)
    await runs.fail(claim, error)
    assert (await runs.get(row.uid, actor)).fallback_result == {"score": 17}
    assert (await service.list(DeliveryQuery(run_id=row.uid), actor))["total"] == 2
    with pytest.raises(DomainError) as stale:
        await runs.fail(claim, error)
    assert stale.value.code == "STALE_ATTEMPT"
    assert (await service.list(DeliveryQuery(run_id=row.uid), actor))["total"] == 2
