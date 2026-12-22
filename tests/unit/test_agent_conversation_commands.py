"""会话新字段边界与历史请求摘要兼容。"""
import pytest
from pydantic import ValidationError

from agent_platform.modules.agents.schemas import CreateThreadCommand, SendMessageCommand
from agent_platform.shared.json import digest


def test_legacy_send_digest_does_not_gain_optional_cas_field():
    legacy = {"content": "继续", "structured_input": None, "idempotency_key": "old",
              "debug_revision": None, "policy_context": None}
    command = SendMessageCommand.model_validate(legacy)
    assert command.idempotency_payload() == legacy
    assert digest(command.idempotency_payload()) == digest(legacy)
    explicit_null = command.model_copy(update={"expected_profile_revision": None})
    assert explicit_null.idempotency_payload() == legacy


def test_debug_adoption_digest_binds_expected_and_target_revisions():
    command = SendMessageCommand(content="继续", idempotency_key="new", debug_revision=3,
                                 expected_profile_revision=2)
    assert command.idempotency_payload()["expected_profile_revision"] == 2
    assert digest(command.idempotency_payload()) != digest(command.model_copy(
        update={"expected_profile_revision": 1}).idempotency_payload())
    with pytest.raises(ValidationError, match="debug_revision"):
        SendMessageCommand(content="普通", idempotency_key="new", expected_profile_revision=2)


@pytest.mark.parametrize("key", ["", "a" * 121])
def test_creation_key_bounds(key):
    with pytest.raises(ValidationError):
        CreateThreadCommand(profile_id="profile", idempotency_key=key)
