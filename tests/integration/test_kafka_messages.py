"""真实 MySQL 消息台账、原文权限、事务恢复与 Worker 回放验证。"""

import asyncio
import base64
import json
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr
from runtime_fixtures import human_access_token
from sqlalchemy import func, select, update
from test_external_adapters import adapter_context as adapter_context

from agent_platform.adapters.kafka.config import KafkaSettings
from agent_platform.adapters.kafka.inbound import InputRecord, KafkaInputService
from agent_platform.adapters.kafka.models import (
    InboxStatus,
    KafkaInbox,
)
from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    PublishCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.messages.contracts import MessageAction, StorageStatus
from agent_platform.modules.messages.operations import MessageOperations
from agent_platform.modules.messages.reader import MessageReader
from agent_platform.modules.messages.schemas import (
    MessageOperationCommand,
    MessageQuery,
    MessageReplayCommand,
    MessageReprocessCommand,
    VersionMode,
)
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def config(key: str, scenario: str) -> KafkaSettings:
    """仅装配输入服务，不需要 broker 连接；真实 broker 路径另有集成用例。"""
    return KafkaSettings(
        enabled=True,
        bootstrap_servers=["127.0.0.1:19092"],
        input_topic="message-test",
        source_id=new_id(),
        service_token=SecretStr(key),
        allowed_scenarios=[scenario],
    )


def record(scenario: str, offset: int = 0, *, request_id: str | None = None) -> InputRecord:
    """业务字段与 broker 元数据独立，headers 故意包含重复和 null。"""
    payload = {
        "business_id": "validation-business",
        "request_id": request_id or new_id(),
        "scenario": scenario,
        "subject_id": "customer",
        "event_time": datetime.now(UTC).isoformat(),
        "data": {"score": 9},
    }
    return InputRecord(
        topic="message-test",
        partition=0,
        offset=offset,
        value=json.dumps(payload).encode(),
        key=b"key\xff",
        headers=(("tag", b"a"), ("tag", b""), ("empty", None)),
        timestamp=1700000000000,
    )


async def test_message_bytes_dedup_filters_and_permissions(adapter_context):
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    original = record(policy.scenario)
    receipts = await asyncio.gather(inputs.accept(original), inputs.accept(original))
    assert receipts[0].run_id == receipts[1].run_id
    duplicate = InputRecord(
        topic=original.topic,
        partition=0,
        offset=1,
        value=original.value,
        key=original.key,
        headers=original.headers,
        timestamp=original.timestamp,
    )
    assert (await inputs.accept(duplicate)).run_id == receipts[0].run_id
    for offset, value in ((2, b"not-json"), (3, None), (4, b"")):
        assert (
            await inputs.accept(
                InputRecord(topic=original.topic, partition=0, offset=offset, value=value)
            )
        ).status == InboxStatus.REJECTED
    reader = MessageReader(database)
    page = await reader.list(MessageQuery(policy_id=policy.uid, limit=1), admin)
    assert page.total == 2 and len(page.items) == 1
    missing = await reader.list(MessageQuery(unclassified=True), admin)
    assert missing.total == 3
    first = (await reader.list(MessageQuery(policy_id=policy.uid), admin)).items[-1]
    raw = await reader.payload(first.id, admin)
    assert base64.b64decode(raw.value_base64) == original.value
    assert raw.key_base64 == base64.b64encode(original.key).decode()
    assert [(item.key, item.value_base64) for item in raw.headers] == [
        ("tag", "YQ=="),
        ("tag", ""),
        ("empty", None),
    ]
    assert (await reader.list(MessageQuery(), admin, run_id=receipts[0].run_id)).total == 2
    other = admin.model_copy(update={"tenant_id": new_id()})
    assert (await reader.list(MessageQuery(), other)).total == 0
    with pytest.raises(DomainError, match="消息不存在"):
        await reader.payload(first.id, other)
    reader_only = admin.model_copy(update={"permissions": frozenset({"read"})})
    assert (await reader.get(first.id, reader_only)).id == first.id
    with pytest.raises(DomainError, match="缺少"):
        await reader.payload(first.id, reader_only)
    with pytest.raises(DomainError, match="源坐标"):
        await inputs.accept(InputRecord(topic=original.topic, partition=0, offset=3, value=b""))
    async with database.sessions() as session:
        count = await session.scalar(
            select(func.count()).select_from(Run).where(Run.tenant_id == admin.tenant_id)
        )
        assert count == 1


async def test_temporary_failure_is_visible_and_manual_retry_is_atomic(adapter_context):
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    async with database.sessions.begin() as session:
        await session.execute(
            update(Policy).where(Policy.id == policy.id).values(active_version=None)
        )
    value = record(policy.scenario)
    with pytest.raises(DomainError) as failure:
        await inputs.accept(value)
    assert failure.value.code == "POLICY_NOT_PUBLISHED"
    reader = MessageReader(database)
    message = (await reader.list(MessageQuery(policy_id=policy.uid), admin)).items[0]
    assert message.status == InboxStatus.SUBMIT_RETRY_WAIT and message.run_id is None
    assert (await reader.payload(message.id, admin)).value_text is not None
    assert (await reader.attempts(message.id, MessageQuery(), admin)).items[
        0
    ].error_code == "POLICY_NOT_PUBLISHED"
    async with database.sessions.begin() as session:
        await session.execute(update(Policy).where(Policy.id == policy.id).values(active_version=1))
    operations = MessageOperations(database, settings)
    command = MessageOperationCommand(idempotency_key=new_id())
    results = await asyncio.gather(
        *[
            operations.execute(message.id, command, admin, action=MessageAction.RETRY)
            for _ in range(2)
        ]
    )
    assert results[0].id == results[1].id and results[0].run_id
    accepted = await reader.get(message.id, admin)
    assert accepted.status == InboxStatus.ACCEPTED and accepted.submit_attempts == 2
    assert (await reader.attempts(message.id, MessageQuery(), admin)).total == 2
    run = await RunService(database, settings).get(results[0].run_id, admin)
    assert run.actor_id == admin.internal_id and run.source_kind == "KAFKA"
    assert (await inputs.accept(value)).run_id == run.uid
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == admin.tenant_id)
            )
            == 1
        )


async def test_storage_limit_and_ingestion_limit_are_distinct(adapter_context):
    database, settings, admin, _, key, policy, _ = adapter_context
    kafka = config(key, policy.scenario).model_copy(
        update={"message_max_bytes": 1024, "message_storage_max_bytes": 2048}
    )
    inputs = KafkaInputService(database, settings, kafka)
    for offset, size in ((0, 1500), (1, 3000)):
        assert (
            await inputs.accept(
                InputRecord(topic=kafka.input_topic, partition=0, offset=offset, value=b"x" * size)
            )
        ).status == InboxStatus.REJECTED
    reader = MessageReader(database)
    items = (await reader.list(MessageQuery(), admin)).items
    assert items[0].storage_status == StorageStatus.TOO_LARGE
    assert items[0].payload_size == 3000
    assert (await reader.payload(items[0].id, admin)).value_base64 is None
    assert items[1].storage_status == StorageStatus.AVAILABLE
    assert len(base64.b64decode((await reader.payload(items[1].id, admin)).value_base64)) == 1500


async def test_reprocess_versions_and_async_replay_execute_in_worker(adapter_context):
    database, settings, admin, _, key, policy, _ = adapter_context
    runtime = Runtime(database, settings)
    try:
        inputs = KafkaInputService(database, settings, config(key, policy.scenario))
        accepted = await inputs.accept(record(policy.scenario))
        worker = WorkerExecutor(database, settings, runtime)
        await worker.execute(accepted.run_id)
        runs = RunService(database, settings)
        source = await runs.get(accepted.run_id, admin)
        assert source.status == RunStatus.SUCCEEDED
        reader = MessageReader(database)
        message = (await reader.list(MessageQuery(), admin)).items[0]
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            candidate = await rules.create(
                policy.uid, CreateChangeCommand(bundle=source.bundle, base_version=1), admin
            )
            revision = RevisionCommand(expected_revision=1)
            await rules.check(candidate.uid, revision, admin)
            await rules.submit_review(candidate.uid, revision, admin)
            await rules.approve(candidate.uid, revision, admin)
            await rules.publish(candidate.uid, PublishCommand(idempotency_key=new_id()), admin)
        operations = MessageOperations(database, settings)
        original = await operations.execute(
            message.id,
            MessageReprocessCommand(idempotency_key=new_id()),
            admin,
            action=MessageAction.REPROCESS,
        )
        current = await operations.execute(
            message.id,
            MessageReprocessCommand(idempotency_key=new_id(), version_mode=VersionMode.CURRENT),
            admin,
            action=MessageAction.REPROCESS,
        )
        original_run = await runs.get(original.run_id, admin)
        current_run = await runs.get(current.run_id, admin)
        assert original_run.business_id == current_run.business_id == source.business_id
        assert original_run.policy_version == 1 and current_run.policy_version == 2
        assert original_run.inputs == source.inputs and current_run.inputs == source.inputs
        assert (
            original_run.source_run_id == source.id and original_run.source_message_id is not None
        )
        command = MessageReplayCommand(idempotency_key=new_id())
        replay = await operations.execute(message.id, command, admin, action=MessageAction.REPLAY)
        assert replay.status == "ACCEPTED" and replay.run_id
        assert (await runs.get(replay.run_id, admin)).status == RunStatus.QUEUED
        await worker.execute(replay.run_id, "REPLAY")
        replay_run = await runs.get(replay.run_id, admin)
        assert replay_run.business_id == source.business_id
        assert replay_run.status == RunStatus.SUCCEEDED and replay_run.result == source.result
        assert replay_run.source_run_id == source.id
        assert (
            await operations.execute(message.id, command, admin, action=MessageAction.REPLAY)
        ).run_id == replay.run_id
        other = await inputs.accept(record(policy.scenario, offset=1))
        mismatch = await operations.execute(
            message.id,
            MessageReplayCommand(idempotency_key=new_id(), source_run_id=other.run_id),
            admin,
            action=MessageAction.REPLAY,
        )
        assert mismatch.status == "FAILED" and mismatch.error_code == "MESSAGE_RUN_MISMATCH"
        assert (await reader.list(MessageQuery(), admin, run_id=replay.run_id)).total == 1
        assert (await runs.get(source.uid, admin)).policy_version == 1
    finally:
        await runtime.close()


async def test_http_message_filters_and_payload_permission(adapter_context):
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    await inputs.accept(record(policy.scenario))
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + key},
        ) as client:
            # 服务密钥无管理接口访问权；使用真实 MFA 人工会话验证目录过滤及正文边界。
            denied = await client.get("/admin/riskcenter/kafka/messages")
            assert denied.status_code == 403 and denied.json()["error"]["code"] == "HUMAN_REQUIRED"
            client.headers["Authorization"] = "Bearer " + await human_access_token(database, settings, admin)
            response = await client.get("/admin/riskcenter/kafka/messages", params={"policy_id": policy.uid})
            assert response.status_code == 200, response.text
            message = response.json()["items"][0]
            assert "raw_value" not in message and "allowed_scenarios" not in message
            assert (
                await client.get(f"/admin/riskcenter/kafka/messages/{message['id']}/payload",
                                 headers={"Authorization": "Bearer " + key})
            ).status_code == 403
            limited = await inputs.identity.actor(Permission.READ)
            with pytest.raises(DomainError) as forbidden:
                await MessageReader(database).payload(message["id"], limited)
            assert forbidden.value.status_code == 403
            assert (
                await client.get(
                    "/admin/riskcenter/kafka/messages", params={"policy_id": policy.uid, "unclassified": "true"}
                )
            ).status_code == 422
            assert (
                await client.get(
                    "/admin/riskcenter/kafka/messages", params={"created_from": "2026-01-01T00:00:00"}
                )
            ).status_code == 422


async def test_run_and_message_link_rollback_and_restore(adapter_context, monkeypatch):
    """在 run flush 后注入退出，真实事务必须同时回滚运行与关联。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    original_accept = RunService.accept_evaluation

    async def interrupted(self, session, command, actor, *, origin=None):
        await original_accept(self, session, command, actor, origin=origin)
        raise RuntimeError("测试注入：接受后、关联提交前退出")

    value = record(policy.scenario)
    with monkeypatch.context() as patch:
        patch.setattr(RunService, "accept_evaluation", interrupted)
        with pytest.raises(RuntimeError, match="测试注入"):
            await inputs.accept(value)
    reader = MessageReader(database)
    message = (await reader.list(MessageQuery(), admin)).items[0]
    assert message.status == InboxStatus.RECEIVED and message.run_id is None
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Run).where(Run.tenant_id == admin.tenant_id)
            )
            == 0
        )
    accepted = await inputs.accept(value)
    assert accepted.run_id
    assert (await reader.get(message.id, admin)).run_id == accepted.run_id
    assert (await reader.operations(message.id, MessageQuery(), admin)).total == 1


async def test_submission_budget_and_explicit_retry(adapter_context):
    """自动提交预算耗尽可见；人工新确认只执行一次，不重写历史尝试。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    bounded = settings.model_copy(update={"kafka_message_submit_max_attempts": 1})
    inputs = KafkaInputService(database, bounded, config(key, policy.scenario))
    async with database.sessions.begin() as session:
        await session.execute(
            update(Policy).where(Policy.id == policy.id).values(active_version=None)
        )
    value = record(policy.scenario)
    with pytest.raises(DomainError):
        await inputs.accept(value)
    reader = MessageReader(database)
    message = (await reader.list(MessageQuery(), admin)).items[0]
    async with database.sessions.begin() as session:
        await session.execute(
            update(KafkaInbox).where(KafkaInbox.uid == message.id).values(next_attempt_at=None)
        )
    refused = await inputs.accept(value)
    assert (
        refused.error_code == "MESSAGE_SUBMIT_EXHAUSTED" and refused.status == InboxStatus.REJECTED
    )
    async with database.sessions.begin() as session:
        await session.execute(update(Policy).where(Policy.id == policy.id).values(active_version=1))
    operation = await MessageOperations(database, bounded).execute(
        message.id,
        MessageOperationCommand(idempotency_key=new_id()),
        admin,
        action=MessageAction.RETRY,
    )
    assert operation.status == "ACCEPTED" and operation.run_id
    stats = await reader.statistics(MessageQuery(), admin)
    assert stats.total_messages == 1 and stats.pending_messages == 0 and stats.stored_bytes > 0


@pytest.mark.parametrize("disabled", [True, False])
async def test_manual_recovery_uses_live_caller_after_source_revocation(adapter_context, disabled):
    """服务停用或撤权只阻断自动接收；人工恢复固定当前身份且保留来源事实。"""
    database, settings, admin, service, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    caller = admin.model_copy(
        update={
            "permissions": frozenset({Permission.READ, Permission.DATA_READ, Permission.EXECUTE})
        }
    )
    async with database.sessions.begin() as session:
        await session.execute(
            update(Identity)
            .where(Identity.id == caller.internal_id)
            .values(permissions=sorted(caller.permissions))
        )
        await session.execute(
            update(Policy).where(Policy.id == policy.id).values(active_version=None)
        )
    value = record(policy.scenario)
    with pytest.raises(DomainError):
        await inputs.accept(value)
    reader = MessageReader(database)
    message = (await reader.list(MessageQuery(), caller)).items[0]
    raw = await reader.payload(message.id, caller)
    async with database.sessions.begin() as session:
        await session.execute(update(Policy).where(Policy.id == policy.id).values(active_version=1))
        await session.execute(
            update(Identity)
            .where(Identity.id == service.internal_id)
            .values(enabled=not disabled, permissions=[Permission.READ])
        )
    with pytest.raises(DomainError):
        await inputs.accept(value)
    operations = MessageOperations(database, settings)
    denied = caller.model_copy(
        update={"permissions": frozenset({Permission.READ, Permission.DATA_READ})}
    )
    command = MessageOperationCommand(idempotency_key=new_id())
    with pytest.raises(DomainError):
        await operations.execute(message.id, command, denied, action=MessageAction.RETRY)
    assert (await reader.operations(message.id, MessageQuery(), caller)).total == 0
    receipt = await operations.execute(message.id, command, caller, action=MessageAction.RETRY)
    assert receipt.status == "ACCEPTED" and receipt.actor_id == caller.id
    run = await RunService(database, settings).get(receipt.run_id, caller)
    assert run.actor_id == caller.internal_id and set(run.permissions) == caller.permissions
    assert (await reader.payload(message.id, caller)) == raw
    async with database.sessions() as session:
        original = await session.scalar(select(KafkaInbox).where(KafkaInbox.uid == message.id))
        assert original.actor_id == service.internal_id
    attempts = (await reader.attempts(message.id, MessageQuery(), caller)).items
    assert [attempt.actor_id for attempt in attempts] == [caller.id, service.id]
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(run.uid)
        assert (
            await RunService(database, settings).get(run.uid, caller)
        ).status == RunStatus.SUCCEEDED
        assert (await reader.get(message.id, caller)).status == InboxStatus.ACCEPTED
    finally:
        await runtime.close()


async def test_raw_metadata_budget_and_null_roundtrip(adapter_context):
    """保存预算包含 key/header；空值、空字节和非法 UTF8 仍保持逐字节事实。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    kafka = config(key, policy.scenario).model_copy(update={"message_storage_max_bytes": 1024})
    inputs = KafkaInputService(database, settings, kafka)
    originals = [
        InputRecord(topic=kafka.input_topic, partition=0, offset=0, value=None),
        InputRecord(topic=kafka.input_topic, partition=0, offset=1, value=b"", key=b""),
        InputRecord(
            topic=kafka.input_topic,
            partition=0,
            offset=2,
            value=b"\xff",
            headers=(("标记", b"\xff"),),
        ),
        InputRecord(topic=kafka.input_topic, partition=0, offset=3, value=b"x", key=b"k" * 1024),
        InputRecord(
            topic=kafka.input_topic,
            partition=0,
            offset=4,
            value=b"x",
            headers=(("标记", b"h" * 1024),),
        ),
    ]
    for original in originals:
        assert (await inputs.accept(original)).status == InboxStatus.REJECTED
    reader = MessageReader(database)
    messages = {item.offset: item for item in (await reader.list(MessageQuery(), admin)).items}
    null = await reader.payload(messages[0].id, admin)
    empty = await reader.payload(messages[1].id, admin)
    binary = await reader.payload(messages[2].id, admin)
    assert null.value_base64 is None and null.key_base64 is None
    assert empty.value_base64 == "" and empty.value_text == "" and empty.key_base64 == ""
    assert binary.value_base64 == "/w==" and binary.value_text is None
    assert binary.headers[0].key == "标记" and binary.headers[0].value_base64 == "/w=="
    for offset in (3, 4):
        item = messages[offset]
        assert item.storage_status == StorageStatus.TOO_LARGE
        assert item.metadata_size == originals[offset].metadata_size
        payload = await reader.payload(item.id, admin)
        assert payload.value_base64 is None and payload.key_base64 is None and not payload.headers


async def test_concurrent_offsets_share_one_business_run(adapter_context):
    """不同源坐标同时接受同一业务请求，均应产生可确认回执并关联同一运行。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    original = record(policy.scenario)
    receipts = await asyncio.gather(
        *[
            inputs.accept(
                InputRecord(topic=original.topic, partition=offset, offset=0, value=original.value)
            )
            for offset in range(4)
        ]
    )
    assert len({receipt.run_id for receipt in receipts}) == 1
    assert all(receipt.status == InboxStatus.ACCEPTED for receipt in receipts)
    assert (await MessageReader(database).list(MessageQuery(), admin)).total == 4


@pytest.mark.parametrize("invalid", ["NaN", "Infinity", "1e999", '"\\ud800"'])
async def test_noncanonical_json_is_persistently_rejected(adapter_context, invalid):
    """非有限数和无效 Unicode 必须可确认拒绝，不能变成无限阻塞的 RECEIVED。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    inputs = KafkaInputService(database, settings, config(key, policy.scenario))
    original = record(policy.scenario)
    raw = original.value.replace(b'"score": 9', ('"score": ' + invalid).encode())
    receipt = await inputs.accept(
        InputRecord(topic=original.topic, partition=0, offset=0, value=raw)
    )
    assert receipt.status == InboxStatus.REJECTED and receipt.error_code == "INVALID_KAFKA_PAYLOAD"
    reader = MessageReader(database)
    message = (await reader.list(MessageQuery(), admin)).items[0]
    assert message.submit_attempts == 1 and message.run_id is None
    assert base64.b64decode((await reader.payload(message.id, admin)).value_base64) == raw
