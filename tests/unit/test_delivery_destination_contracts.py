"""目标配置不可混用协议或覆盖事件身份，旧输出序列化保持兼容。"""

import pytest
from pydantic import ValidationError

from agent_platform.modules.deliveries.destination_schemas import DestinationConfiguration
from agent_platform.modules.policies.output_contracts import ResultOutput


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@example.com/a",
        "https://example.com/a?token=s",
        "https://example.com/a#fragment",
        "wss://example.com/a",
        "https://example.com/a\\b",
        "https://example.com//evil",
    ],
)
def test_http_address_rejects_wrong_protocol_or_hidden_credentials(url):
    with pytest.raises(ValidationError):
        DestinationConfiguration(kind="http", url=url)


@pytest.mark.parametrize(
    "name",
    ["Host", "Connection", "Upgrade", "Idempotency-Key", "X-Event-ID", "Sec-WebSocket-Key"],
)
def test_authentication_cannot_override_event_identity_or_protocol(name):
    with pytest.raises(ValidationError):
        DestinationConfiguration(
            kind="websocket",
            url="wss://example.com/a",
            auth={"mode": "header", "header_name": name, "token": "secret"},
        )


@pytest.mark.parametrize("kind", ["http", "websocket", "kafka"])
def test_reference_has_no_inline_connection_overrides(kind):
    output = ResultOutput(id="notify", kind=kind, destination_id="a-target")
    assert output.destination_id == "a-target"
    with pytest.raises(ValidationError):
        ResultOutput(id="notify", kind=kind, destination_id="a-target", connection_ref="inline")


def test_old_output_does_not_gain_null_destination_field():
    assert "destination_id" not in ResultOutput(
        id="notify", kind="http", connection_ref="old"
    ).model_dump(mode="json")
