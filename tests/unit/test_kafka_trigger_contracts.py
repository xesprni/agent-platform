"""触发器边界契约：不能通过可省略字段、非法 Topic 或额外身份绕过配置校验。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.kafka_triggers.schemas import (
    CreateKafkaTriggerCommand,
    UpdateKafkaTriggerCommand,
)


@pytest.mark.parametrize("topic", [".", "..", "a b", "a/b", "消息"])
def test_invalid_topic_rejected_on_create_and_patch(topic: str) -> None:
    with pytest.raises(ValidationError):
        CreateKafkaTriggerCommand(
            name="触发器",
            connection_id="connection",
            connection_revision=1,
            topic=topic,
            policy_id="policy",
        )
    with pytest.raises(ValidationError):
        UpdateKafkaTriggerCommand(expected_revision=1, topic=topic)


@pytest.mark.parametrize(
    "field", ["name", "connection_id", "connection_revision", "topic", "policy_id"]
)
def test_optional_patch_field_cannot_be_explicitly_cleared(field: str) -> None:
    with pytest.raises(ValidationError):
        UpdateKafkaTriggerCommand.model_validate({"expected_revision": 1, field: None})


def test_protocol_cannot_supply_trusted_execution_identity() -> None:
    with pytest.raises(ValidationError):
        CreateKafkaTriggerCommand.model_validate(
            {
                "name": "触发器",
                "connection_id": "connection",
                "connection_revision": 1,
                "topic": "configured-topic",
                "policy_id": "policy",
                "service_identity_id": "forged",
            }
        )
