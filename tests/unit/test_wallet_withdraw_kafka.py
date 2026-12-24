"""通过真实映射、终态投递与 Kafka 适配器验证钱包契约，只有会话与 Broker 使用替身。"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.delivery.sinks import KafkaResultSink, SinkRequest
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.modules.deliveries.intent import DeliveryIntentService
from agent_platform.modules.deliveries.models import DeliveryErrors, DeliveryStatus
from agent_platform.modules.deliveries.wallet_withdraw import legacy_wallet_mapping
from agent_platform.modules.policies.cashier_withdraw import CashierWithdrawOrder
from agent_platform.modules.policies.kafka_input_contracts import (
    KafkaInputEntry,
    KafkaInputEvidence,
)
from agent_platform.modules.policies.kafka_input_mapping import KafkaInputError, KafkaInputMapper
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.modules.runs.fallback import FallbackDecision, RunFallback
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.results import project_run_result
from agent_platform.shared.execution_errors import FailureOrigin
from agent_platform.shared.json import digest

ORDER = b"""{"siteId":"demo","userId":9223372036854775807,"orderId":"QA-ONLY",
"amount":123456789012345678.123456789012345678,"usdtRate":0.01,"currency":"PHP",
"createTime":"2026-12-10T11:00:00.123456789Z","orderInfo":"private","envContext":"private"}"""
TOPIC = "wallet_withdraw_risk_result_event"


def mapping() -> KafkaInputEntry:
    schema = {
        "type": "object",
        "properties": {
            "siteId": {"type": ["string", "null"]},
            "userId": {"type": ["integer", "string"]},
            "orderId": {"type": "string"},
            "createTime": {"type": ["string", "number", "null"]},
            "amount": {"type": "number"},
            "usdtRate": {"type": "number"},
        },
    }
    return KafkaInputEntry.model_validate(
        {
            "trigger_id": "qa-trigger",
            "source_revision": 3,
            "source_schema": schema,
            "source_schema_digest": digest(schema),
            "request": CashierWithdrawOrder.REQUEST,
            "cashier_withdraw_v1_site": "demo",
        }
    )


@pytest.mark.parametrize(
    "change,field",
    [
        ({"siteId": "other"}, "siteId"),
        ({"userId": True}, "userId"),
        ({"userId": 9223372036854775808}, "userId"),
        ({"userId": "1e6"}, "userId"),
    ],
)
def test_order_identity_checked_before_routing(change, field):
    with pytest.raises(KafkaInputError) as error:
        KafkaInputMapper.routing_identity(mapping(), {**json.loads(ORDER), **change})
    assert error.value.diagnostics[0].source_pointer == f"/{field}"


def test_instant_and_amount_without_rate():
    order = json.loads(ORDER)
    order.update(createTime=None, createTimeStamp=1800000000123)
    assert CashierWithdrawOrder.event_time(order) == CashierWithdrawOrder.event_time(
        {"createTime": "1800000000.123000000"}
    )
    assert CashierWithdrawOrder.context({"amount": 100, "currency": "PHP"})["amount_usdt"] == ""
    assert (
        CashierWithdrawOrder.context({"amount": "40.500", "currency": "USDT"})["amount_usdt"]
        == "40.5"
    )


@pytest.mark.parametrize(
    "signal,level,score,status",
    [
        ("PASS", "LOW", 10, RunStatus.SUCCEEDED),
        ("REVIEW", "MEDIUM", 60, RunStatus.SUCCEEDED),
        ("REJECT", "HIGH", 90, RunStatus.SUCCEEDED),
        ("REVIEW", "MEDIUM", 60, RunStatus.FAILED),
        ("REVIEW", "MEDIUM", 60, RunStatus.TIMED_OUT),
        ("INVALID", "MEDIUM", 60, RunStatus.SUCCEEDED),
    ],
)
@pytest.mark.parametrize("custom", [False, True], ids=["已发布旧版本", "策略映射"])
async def test_frozen_wallet_wire_and_retries(signal, level, score, status, custom):
    fallback = status != RunStatus.SUCCEEDED
    order_id = f"QA-{status}"
    order_bytes = ORDER.replace(b"QA-ONLY", order_id.encode())
    entry = mapping()
    assert KafkaInputMapper.routing_identity(entry, json.loads(order_bytes)) == (
        order_id,
        "9223372036854775807",
    )
    cmd = KafkaInputMapper.evaluation(
        entry,
        json.loads(order_bytes),
        "withdraw_risk",
        KafkaInputEvidence(trigger_revision=3),
        raw_value=order_bytes,
    )
    assert cmd.data["wallet_order"]["amount_usdt"] == "1234567890123456.78123456789012345678"
    config = legacy_wallet_mapping("test")
    output = ResultOutput(
        id="wallet",
        kind="kafka",
        connection_ref="broker@r1",
        topic=TOPIC,
        sources=["KAFKA"],
        kafka=config if custom else None,
        wallet_withdraw_v1_environment=None if custom else "test",
    )
    result = {
        "decision": signal,
        "priority_level": level,
        "score": score,
        "reason": "测试原因",
        "reason_code": "RULE_01",
    }
    connection = {
        "id": "broker",
        "revision": 1,
        "kind": "kafka",
        "config": {"kafka_bootstrap_servers": ["qa:9092"]},
    }
    run = Run(
        uid="qa-run",
        id=1,
        tenant_id="qa",
        actor_id=1,
        scenario=cmd.scenario,
        kind="RULE",
        mode="ONLINE",
        source_kind="KAFKA",
        request_id=cmd.request_id,
        business_id=cmd.business_id,
        status=status,
        inputs=KafkaInputMapper.inputs(cmd),
        result=None if fallback else result,
        bundle={
            "schema_version": 2,
            "graph": {"nodes": [{"id": "output", "kind": "output"}]},
            "outputs": [output.model_dump(mode="json")],
            "connections": {"broker@r1": connection},
            "fallback": {
                "result": result,
                **({"business_id_field": "withdraw_order_id"} if custom else {}),
            },
        },
    )
    run.bundle_digest = digest(run.bundle)
    run.fallback_result = RunFallback.select(
        FallbackDecision(
            kind=run.kind,
            status=status,
            origin=FailureOrigin.TIMEOUT
            if status == RunStatus.TIMED_OUT
            else FailureOrigin.EXECUTION,
            bundle=run.bundle,
            bundle_digest=run.bundle_digest,
            business_id=run.business_id,
            maximum_bytes=1024,
        )
    )
    if fallback and custom:
        assert run.fallback_result == {**result, "withdraw_order_id": order_id}
        assert (
            project_run_result(run.result, run.fallback_result).effective_result
            == run.fallback_result
        )
    session = AsyncMock(spec=AsyncSession)
    await DeliveryIntentService.stage(session, run, datetime(2026, 12, 10, 12, tzinfo=UTC))
    delivery = session.add.call_args.args[0]
    assert delivery.public_run_id == run.uid
    if signal == "INVALID":
        assert (delivery.status, delivery.error_code, delivery.payload) == (
            DeliveryStatus.FAILED,
            "OUTPUT_CASE_MISSING" if custom else DeliveryErrors.WALLET_CONTRACT,
            {},
        )
        return
    producer = AsyncMock()
    producer.send_and_wait.return_value = SimpleNamespace(topic=TOPIC, partition=2, offset=3)
    send = SinkRequest(
        delivery_id="qa",
        tenant_id="qa",
        event_id=delivery.event_id,
        payload=delivery.payload,
        payload_digest=delivery.payload_digest,
        output=output,
        redis_command=None,
        expires_at=None,
        kafka_key=delivery.target.get("kafka_key"),
    )
    for _ in range(2):
        receipt = await KafkaResultSink().send(send, PoolResource(producer=producer))
        assert receipt == {"topic": TOPIC, "partition": 2, "offset": 3}
    first, second = producer.send_and_wait.call_args_list
    assert first == second and first.args == (TOPIC,) and first.kwargs["key"] == order_id.encode()
    event = json.loads(first.kwargs["value"])
    Draft202012Validator(config.body_schema).validate(event)
    assert set(event) == {
        "schema_version",
        "message_id",
        "idempotency_key",
        "trace_id",
        "source",
        "business_code",
        "scene_code",
        "event_time",
        "decision_time",
        "payload",
        "metadata",
    }
    payload = event["payload"]
    assert set(payload) == {
        "request_id",
        "withdraw_order_id",
        "order_id",
        "account_order_id",
        "third_order_id",
        "user_id",
        "riskResult",
        "priority_level",
        "score",
        "final_reason",
        "hit_codes",
        "amount_usdt",
        "currency",
        "withdraw_channel",
        "chain",
        "token_id",
        "module_results",
        "manual_review_reason",
    }
    assert (
        event["schema_version"] == "1.0"
        and event["idempotency_key"]
        == payload["withdraw_order_id"]
        == payload["order_id"]
        == order_id
    )
    assert event["metadata"]["payload_hash"] == digest(payload)
    assert (
        event["metadata"]["environment"] == "test" and event["business_code"] == "WALLET_WITHDRAW"
    )
    assert "private" not in first.kwargs["value"].decode()
    module = payload["module_results"][0]
    expected_signal = "REJECT" if signal == "REJECT" else "REVIEW"
    assert payload["riskResult"] == module["decision_signal"] == expected_signal
    assert payload["user_id"] == "9223372036854775807"
    assert (payload["score"], payload["priority_level"], payload["hit_codes"]) == (
        score,
        level,
        ["RULE_01"],
    )
    assert (module["module"] == "POLICY_FALLBACK") == fallback
    if signal == "PASS":
        assert payload["manual_review_reason"] == "决策通过，申请仍需人工审核。"
    elif signal == "REVIEW":
        assert payload["manual_review_reason"] == result["reason"]
    else:
        assert payload["manual_review_reason"] == ""
