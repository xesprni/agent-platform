"""HTTP/WS 结果目标约束、确认元数据和固定事件身份回归。"""

import json

import httpx
import pytest
from pydantic import ValidationError

from agent_platform.adapters.delivery.sinks import SinkRequest
from agent_platform.adapters.delivery.web_sinks import HttpCallbackSink
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.modules.deliveries.worker import DeliveryWorker
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.shared.contracts import DomainError


def request(kind="http", path="/callback"):
    return SinkRequest(
        delivery_id="delivery",
        tenant_id="tenant",
        event_id="risk-result:run",
        payload={"event_id": "risk-result:run", "run_id": "run", "result": {"score": 9}},
        payload_digest="fixed",
        output=ResultOutput(id="target", kind=kind, connection_ref="target", path=path),
        redis_command=None,
        expires_at=None,
    )


@pytest.mark.parametrize(
    "path",
    ["//other-host/hook", "https://other/hook", "/hook?token=secret", "/hook#fragment", "/\\other"],
)
def test_web_output_cannot_redirect_fixed_target(path):
    with pytest.raises(ValidationError):
        request(path=path)


def test_legacy_output_serialization_does_not_gain_new_null_fields():
    legacy = ResultOutput(id="kafka", kind="kafka", connection_ref="broker", topic="result")
    assert "path" not in legacy.model_dump(mode="json")


async def test_http_callback_posts_json_with_stable_event_identity_and_response_evidence():
    captured = []

    def receive(req):
        captured.append(req)
        return httpx.Response(
            202, text="accepted", headers={"X-Request-ID": "ack-1", "Set-Cookie": "secret-cookie"}
        )

    async with httpx.AsyncClient(
        base_url="https://external.test",
        auth=("user", "password"),
        transport=httpx.MockTransport(receive),
    ) as client:
        receipt = await HttpCallbackSink().send(request(), PoolResource(client=client))
    assert len(captured) == 1
    assert captured[0].method == "POST" and str(captured[0].url) == "https://external.test/callback"
    assert captured[0].headers["Idempotency-Key"] == "risk-result:run"
    assert captured[0].headers["authorization"].startswith("Basic ")
    assert json.loads(captured[0].content)["result"] == {"score": 9}
    assert receipt["http_status"] == 202
    assert receipt["event_id"] == "risk-result:run"
    assert receipt["response_body"] == "accepted"
    assert receipt["response_body_truncated"] is False
    assert {"name": "x-request-id", "value": "ack-1"} in receipt["response_headers"]
    assert "secret-cookie" not in str(receipt)


@pytest.mark.parametrize("status,retryable", [(302, False), (401, False), (429, True), (503, False)])
async def test_http_rejection_classification_and_no_redirect(status, retryable):
    captured = []

    def receive(req):
        captured.append(req)
        return httpx.Response(status, headers={"Location": "https://different.test/"})

    async with httpx.AsyncClient(
        base_url="https://external.test", transport=httpx.MockTransport(receive)
    ) as client:
        with pytest.raises(DomainError) as failure:
            await HttpCallbackSink().send(request(), PoolResource(client=client))
    assert DeliveryWorker._send_failure(failure.value).retryable is retryable
    assert len(captured) == 1


def test_kafka_size_rejection_is_failed_and_transport_timeout_remains_unknown():
    from aiokafka.errors import KafkaTimeoutError, MessageSizeTooLargeError

    from agent_platform.modules.deliveries.worker import DeliveryWorker

    rejected = DeliveryWorker._send_failure(MessageSizeTooLargeError())
    assert rejected.error_code == "KAFKA_MESSAGE_TOO_LARGE"
    assert not rejected.uncertain and not rejected.retryable
    assert DeliveryWorker._send_failure(KafkaTimeoutError()).uncertain


@pytest.mark.parametrize("length,truncated", [(0, False), (65536, False), (70000, True)])
async def test_http_receipt_bounds_body_and_keeps_repeated_headers(length, truncated):
    async with httpx.AsyncClient(
        base_url="https://external.test",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                content=b"x" * length,
                headers=[("X-Trace", "first"), ("X-Trace", "second")],
            )
        ),
    ) as client:
        receipt = await HttpCallbackSink().send(request(), PoolResource(client=client))
    assert len(receipt["response_body"]) == min(length, 65536)
    assert receipt["response_body_truncated"] is truncated
    assert [h["value"] for h in receipt["response_headers"] if h["name"] == "x-trace"] == [
        "first",
        "second",
    ]


async def test_http_success_body_read_error_does_not_cause_duplicate_delivery():
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial"
            raise httpx.ReadError("response interrupted")

    async with httpx.AsyncClient(
        base_url="https://external.test",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=BrokenStream())),
    ) as client:
        receipt = await HttpCallbackSink().send(request(), PoolResource(client=client))
    assert receipt["http_status"] == 200
    assert receipt["response_body_read_error"] is True


async def test_http_success_slow_body_remains_confirmed_with_incomplete_evidence():
    import asyncio

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(1)
            yield b"late body"

    async with httpx.AsyncClient(
        base_url="https://external.test",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=SlowStream())),
    ) as client:
        receipt = await HttpCallbackSink().send(request(), PoolResource(client=client))
    assert receipt["http_status"] == 200
    assert receipt["response_body_read_error"] is True
