"""策略业务编号的边界校验；不使用替身冒充消息或扫描的持久受理。"""

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agent_platform.adapters.kafka.models import KafkaInbox
from agent_platform.modules.agents.tools.rules import SimulateRuleInput
from agent_platform.modules.changes.schemas import SimulationCommand
from agent_platform.modules.messages.contracts import StorageStatus
from agent_platform.modules.messages.service import KafkaMessageService
from agent_platform.modules.schedules.scan import DataScanRunner, ScanEvent
from agent_platform.modules.schedules.schemas import ScanCursor
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize("schema", [SimulationCommand, SimulateRuleInput])
def test_new_simulation_requires_explicit_business_id(schema) -> None:
    """HTTP和模型可见工具都要求显式编号，不能借主体或请求号补填。"""
    with pytest.raises(ValidationError):
        schema.model_validate({"expected_revision": 1, "inputs": {}})
    parsed = schema.model_validate(
        {"expected_revision": 1, "business_id": "Order-0001", "inputs": {}}
    )
    assert parsed.business_id == "Order-0001"


def test_scan_preflights_entire_batch_before_accepting_any_event() -> None:
    """批内后一条缺编号也整体拒绝，调用者不能据此前移游标。"""
    first = {
        "event_id": "a",
        "event_time": "2026-01-01T01:00:00Z",
        "subject_id": "subject",
        "business_id": "Order-0001",
        "data": {},
    }
    second = {**first, "event_id": "b"}
    second.pop("business_id")
    with pytest.raises(ValidationError):
        ScanEvent.model_validate(second)
    with pytest.raises(DomainError) as caught:
        DataScanRunner._events(
            [first, second],
            ScanCursor(event_time=datetime(2026, 1, 1, tzinfo=UTC)),
            datetime(2026, 1, 2, tzinfo=UTC),
            2,
        )
    assert caught.value.code == "SCAN_EVENT_INVALID"


def test_kafka_missing_business_id_is_a_permanent_payload_error() -> None:
    """消息原文边界明确拒绝缺字段，不进入重试数据库接受路径。"""
    payload = {
        "request_id": "validation-request",
        "scenario": "validation",
        "subject_id": "subject",
        "event_time": "2026-01-01T01:00:00Z",
        "data": {},
    }
    raw = json.dumps(payload).encode()
    inbox = KafkaInbox(
        storage_status=StorageStatus.AVAILABLE,
        raw_value=raw,
        message_max_bytes=len(raw),
        allowed_scenarios=["validation"],
    )
    with pytest.raises(DomainError) as caught:
        KafkaMessageService.command(inbox)
    assert caught.value.code == "INVALID_KAFKA_PAYLOAD"
