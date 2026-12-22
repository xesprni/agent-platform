"""真实 MySQL 验证业务编号在回放、模拟回执、计划和 Kafka 入口的生命周期。"""

import json
from datetime import UTC, datetime

import pytest
from agent_run_fixtures import accepted_agent_run
from sqlalchemy import func, select
from test_core import bundle, candidate
from test_core import core as core
from test_external_adapters import adapter_context as adapter_context
from test_kafka_messages import config, record
from test_schedules import scheduled as scheduled

from agent_platform.adapters.connectors.base import ConnectorRegistry, ConnectorResult
from agent_platform.adapters.kafka.inbound import InputRecord, KafkaInputService
from agent_platform.adapters.kafka.models import InboxStatus, KafkaInbox
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    ResourcePermissions,
    ScopedToolOptions,
)
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.connections.schemas import CreateConnectionCommand
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.simulation import SimulationService, SimulationTarget
from agent_platform.modules.schedules.models import Schedule
from agent_platform.modules.schedules.scan import DataScanRunner
from agent_platform.modules.schedules.schemas import CreateScheduleCommand, ManualTriggerCommand
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


async def test_replay_inherits_or_explicitly_supplies_business_id_without_rewriting_source(core):
    """回放关联号可继承或显式补充，执行仍消费源输入，不能改写来源证据。"""
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor)
    source = await SimulationService(database, settings, PolicyRunner()).evaluate(
        SimulationTarget(id=change_id, policy_id=policy_id, bundle=bundle()),
        {"amount": 7},
        actor,
        business_id="Order-0007",
    )
    source_id = str(source["run_id"])
    replays = ReplayService(database, settings)
    inherited = await replays.evaluate(
        ReplayCommand(source_run_id=source_id, idempotency_key=new_id()), actor
    )
    replay = await RunService(database, settings).get(str(inherited["run_id"]), actor)
    assert replay.business_id == "Order-0007"
    with pytest.raises(DomainError) as mismatch:
        await replays.evaluate(
            ReplayCommand(source_run_id=source_id, idempotency_key=new_id(), business_id="Other"),
            actor,
        )
    assert mismatch.value.code == "BUSINESS_ID_MISMATCH"

    # 明确构造新增编号之前的已完成事实，维护代码不得推测或回填它。
    async with database.sessions.begin() as session:
        old = await session.scalar(select(Run).where(Run.uid == source_id))
        old.business_id = None
        old.inputs = {"amount": 7}
    with pytest.raises(DomainError) as missing:
        await replays.evaluate(
            ReplayCommand(source_run_id=source_id, idempotency_key=new_id()), actor
        )
    assert missing.value.code == "BUSINESS_ID_REQUIRED"
    supplied = await replays.evaluate(
        ReplayCommand(
            source_run_id=source_id, idempotency_key=new_id(), business_id="Historical-0007"
        ),
        actor,
    )
    fresh = await RunService(database, settings).get(str(supplied["run_id"]), actor)
    old = await RunService(database, settings).get(source_id, actor)
    assert fresh.business_id == "Historical-0007"
    assert fresh.inputs["source_inputs"] == old.inputs == {"amount": 7}
    assert old.business_id is None


async def test_existing_agent_simulation_receipt_without_business_id_does_not_run_again(core):
    """新工具缺编号拒绝；已有同摘要回执在实时授权后仍只重读固定子运行。"""
    database, settings, actor = core
    policy_id, change_id = await candidate(database, settings, actor)
    configuration = AgentConfig(
        tools=ScopedToolOptions(builtin=["rules.simulate"]),
        permissions=ResourcePermissions(policy_ids=[policy_id]),
    )
    runs = RunService(database, settings)
    parent = await accepted_agent_run(core, configuration, scenario="business-id-receipt")
    claim = await runs.claim(parent.uid, kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, PolicyRunner())
    old_arguments = {"change_id": change_id, "expected_revision": 1, "inputs": {}}
    with pytest.raises(DomainError) as missing:
        await gateway.run("rules.simulate", old_arguments, "new-call", claim, configuration)
    assert missing.value.code == "BUSINESS_ID_REQUIRED"
    first = await gateway.run(
        "rules.simulate",
        {**old_arguments, "business_id": "Order-0001"},
        "accepted-call",
        claim,
        configuration,
    )
    async with database.sessions.begin() as session:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == parent.id,
                AgentToolReceipt.tool_call_id == "accepted-call",
            )
        )
        receipt.input_digest = digest({"name": "rules.simulate", "arguments": old_arguments})
        child = await session.scalar(select(Run).where(Run.uid == first["run_id"]))
        child.business_id = None
    restored = await gateway.run(
        "rules.simulate", old_arguments, "accepted-call", claim, configuration
    )
    assert restored == first
    async with database.sessions() as session:
        assert await session.scalar(
            select(func.count()).select_from(Run).where(
                Run.tenant_id == actor.tenant_id, Run.kind == "SIMULATION"
            )
        ) == 1


async def test_missing_business_id_schedule_can_stop_but_cannot_create_run(scheduled):
    """旧计划可以暂停；启用和人工触发不允许缺编号创建策略运行。"""
    database, settings, actor, policy = scheduled
    service = ScheduleService(database, settings)
    parameters = {
        "name": "缺编号验证计划",
        "target_kind": "RULE_EVALUATION",
        "schedule_type": "interval",
        "interval_seconds": 60,
        "parameters": {"policy_id": policy.uid},
    }
    with pytest.raises(DomainError) as missing:
        await service.create(CreateScheduleCommand.model_validate(parameters), actor)
    assert missing.value.code == "BUSINESS_ID_REQUIRED"
    stopped = await service.create(
        CreateScheduleCommand.model_validate({**parameters, "enabled": False}), actor
    )
    with pytest.raises(DomainError) as resume:
        await service.set_enabled(str(stopped["id"]), True, actor)
    assert resume.value.code == "BUSINESS_ID_REQUIRED"
    assert (await service.set_enabled(str(stopped["id"]), False, actor))["enabled"] is False
    blocked = await service.trigger(
        str(stopped["id"]), ManualTriggerCommand(idempotency_key=new_id()), actor
    )
    assert blocked["status"] == "BLOCKED"
    assert blocked["details"]["error"]["code"] == "BUSINESS_ID_REQUIRED"
    async with database.sessions() as session:
        saved = await session.scalar(select(Schedule).where(Schedule.uid == stopped["id"]))
        assert saved.active_run_id is None


async def test_kafka_missing_business_id_is_persisted_as_rejected(adapter_context):
    """缺字段保留原文和永久拒绝回执，绝不创建无编号运行。"""
    database, settings, admin, _, key, policy, _ = adapter_context
    original = record(policy.scenario)
    value = json.loads(original.value)
    value.pop("business_id")
    invalid = InputRecord(
        topic=original.topic,
        partition=original.partition,
        offset=original.offset,
        value=json.dumps(value).encode(),
    )
    result = await KafkaInputService(database, settings, config(key, policy.scenario)).accept(invalid)
    assert result.status == InboxStatus.REJECTED
    assert result.run_id is None
    async with database.sessions() as session:
        saved = (await session.execute(
            select(KafkaInbox.error_code, KafkaInbox.raw_value).where(
                KafkaInbox.tenant_id == admin.tenant_id,
                KafkaInbox.topic == invalid.topic,
                KafkaInbox.partition == invalid.partition,
                KafkaInbox.offset == invalid.offset,
            )
        )).one()
        assert saved.error_code == "INVALID_KAFKA_PAYLOAD"
        assert saved.raw_value == invalid.value


async def test_scan_missing_business_id_keeps_persistent_cursor_and_accepts_no_partial_batch(scheduled):
    """源响应替身只提供事件；计划、快照、游标及零部分接受均由真实MySQL证明。"""
    database, settings, actor, policy = scheduled
    async with database.sessions() as session:
        source = await ConnectionService(session, settings).create(
            CreateConnectionCommand(name=new_id(), kind="http", config={"base_url": "https://scan.test"}),
            actor,
        )
    service = ScheduleService(database, settings)
    schedule = await service.create(
        CreateScheduleCommand.model_validate({
            "name": "扫描业务编号验证",
            "target_kind": "DATA_SCAN",
            "schedule_type": "interval",
            "interval_seconds": 60,
            "parameters": {
                "policy_id": policy.uid,
                "scan": {
                    "connection_id": source["id"],
                    "connection_revision": 1,
                    "operation": {"connection_ref": source["id"], "path": "/events"},
                    "initial_cursor": {"event_time": "2026-01-01T00:00:00Z", "event_id": ""},
                    "source_consistency": "append_only",
                    "batch_size": 2,
                },
            },
        }),
        actor,
    )
    triggered = await service.trigger(
        str(schedule["id"]),
        ManualTriggerCommand(
            idempotency_key=new_id(),
            window_start=datetime(2026, 1, 1, tzinfo=UTC),
            window_end=datetime(2026, 1, 2, tzinfo=UTC),
        ),
        actor,
    )
    claim = await RunService(database, settings).claim(str(triggered["run_id"]), kind="SCHEDULE")
    assert claim is not None

    class EventSource:
        """返回第二条缺编号的固定合成批次，不伪装外部传输验收。"""

        async def fetch(self, request, context):
            first = {
                "event_id": "a",
                "event_time": "2026-01-01T01:00:00Z",
                "subject_id": "subject",
                "business_id": "Order-0001",
                "data": {},
            }
            second = {**first, "event_id": "b"}
            second.pop("business_id")
            return ConnectorResult(value={"rows": [first, second]})

    runner = DataScanRunner(database, settings, ConnectorRegistry({"http": EventSource()}))
    with pytest.raises(DomainError) as missing:
        await runner.evaluate(claim)
    assert missing.value.code == "SCAN_EVENT_INVALID"
    async with database.sessions() as session:
        saved = await session.scalar(select(Schedule).where(Schedule.uid == schedule["id"]))
        assert saved.scan_cursor == {"event_time": "2026-01-01T00:00:00Z", "event_id": ""}
        assert await session.scalar(
            select(func.count()).select_from(Run).where(
                Run.tenant_id == actor.tenant_id, Run.mode == "DATA_SCAN_EVENT"
            )
        ) == 0
