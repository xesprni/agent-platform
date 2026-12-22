"""通用消息不依赖钱包字段，策略契约、冻结键及异常目标均可独立验证。"""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from agent_platform.adapters.delivery.sinks import KafkaResultSink, SinkRequest
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.modules.deliveries.kafka_projection import KafkaMessageProjection
from agent_platform.modules.policies.kafka_output_contracts import KafkaOutputMapping
from agent_platform.modules.policies.output_contracts import ResultOutput
from agent_platform.shared.contracts import DomainError

SCHEMA = {
    "type": "object",
    "properties": {"ticket": {"type": "array", "items": {"type": "integer"}}},
    "required": ["ticket"],
    "additionalProperties": False,
}
MAPPING = {
    "key": {"path": "source.partition"},
    "body": {"ticket": {"$path": "result.items"}},
    "body_schema": SCHEMA,
}
CONTEXT = {"source": {"partition": "商户-A"}, "result": {"items": [1]}, "event": {}}


def test_shape_and_key_are_independently_frozen():
    context = {**CONTEXT, "result": {"items": [1]}}
    config = KafkaOutputMapping.model_validate(MAPPING)
    message = KafkaMessageProjection(context, 1024).freeze(config)
    context["result"]["items"].append(2)
    assert message.key == "商户-A" and message.body == {"ticket": [1]}
    assert config.model_dump(mode="json") == MAPPING


@pytest.mark.parametrize(
    "change",
    [
        {"body": {"x": {"$typo": "result"}}},
        {"body": {"x": {"$path": "unknown.id"}}},
        {"body": {"x": {"$path": "result", "$cases": {}}}},
        {
            "body_schema": {
                "type": "object",
                "properties": {"x": {"$ref": "https://unused.invalid/t"}},
            }
        },
        {"key": {"literal": []}},
        {"sha256": {"source": "/ticket", "target": "/ticket/hash"}},
    ],
)
def test_invalid_mapping_rejected_at_save(change):
    with pytest.raises(ValidationError):
        KafkaOutputMapping.model_validate({**MAPPING, **change})


@pytest.mark.parametrize(
    "change,code",
    [
        ({"body": {"ticket": {"$path": "result.missing"}}}, "OUTPUT_FIELD_MISSING"),
        ({"body": {"ticket": "wrong type"}}, "OUTPUT_SCHEMA_MISMATCH"),
        ({"body": {"$path": "source.partition"}}, "OUTPUT_BODY_TYPE"),
        (
            {"body": {"ticket": {"$path": "source.partition", "$cases": {"other": []}}}},
            "OUTPUT_CASE_MISSING",
        ),
        (
            {
                "body": {"ticket": [1], "hash": ""},
                "sha256": {"source": "/missing", "target": "/hash"},
            },
            "OUTPUT_HASH_INVALID",
        ),
        ({"body": {"ticket": ["中文" * 400]}}, "PAYLOAD_TOO_LARGE"),
    ],
)
def test_invalid_render_isolated_before_send(change, code):
    config = KafkaOutputMapping.model_validate({**MAPPING, **change})
    with pytest.raises(DomainError) as error:
        KafkaMessageProjection(CONTEXT, 1024).freeze(config)
    assert error.value.code == code


async def test_custom_contract_never_falls_back_to_key_in_body():
    output = ResultOutput.model_validate(
        {
            "id": "custom",
            "kind": "kafka",
            "topic": "new.v1",
            "connection_ref": "test",
            "kafka": MAPPING,
        }
    )
    request = SinkRequest(
        delivery_id="d",
        tenant_id="t",
        event_id="e",
        payload={"run_id": "unrelated"},
        payload_digest="digest",
        output=output,
        redis_command=None,
        expires_at=None,
    )
    producer = AsyncMock()
    with pytest.raises(DomainError, match="消息键"):
        await KafkaResultSink().send(request, PoolResource(producer=producer))
    producer.send_and_wait.assert_not_called()
