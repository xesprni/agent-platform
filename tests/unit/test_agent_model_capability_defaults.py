"""新登记/显式声明采用保守默认，历史能力读取保持原解释。"""
from copy import deepcopy

from agent_platform.modules.agents.schemas import (
    ModelCapabilities,
    ModelConnectionCommand,
    UpdateModelConnectionCommand,
)


def test_unverified_creation_and_partial_declarations_do_not_claim_capabilities():
    body = {"name": "新模型", "base_url": "https://model.invalid/v1", "model_ids": ["m"], "credential": {"api_key": "synthetic"}}
    created = ModelConnectionCommand.model_validate(body)
    assert created.capabilities.model_dump() == {"streaming": False, "structured_output": False, "temperature": False, "top_p": False}
    partial = {**body, "capabilities": {"streaming": True}, "model_capabilities": {"m": {"structured_output": True}}}
    before = deepcopy(partial)
    selected = ModelConnectionCommand.model_validate(partial)
    assert selected.capabilities.streaming is True and selected.capabilities.temperature is False
    assert selected.model_capabilities["m"].structured_output is True and selected.model_capabilities["m"].streaming is False
    assert partial == before


def test_explicit_updates_are_conservative_but_omission_and_old_reads_preserve_meaning():
    update = UpdateModelConnectionCommand.model_validate({"expected_revision": 1, "capabilities": {"top_p": True}})
    assert update.capabilities.top_p is True and update.capabilities.streaming is False
    unchanged = UpdateModelConnectionCommand(expected_revision=1)
    assert "capabilities" not in unchanged.model_dump(exclude_unset=True)
    historical = ModelCapabilities.model_validate({"structured_output": True})
    assert historical.streaming is True and historical.temperature is True
    explicit = UpdateModelConnectionCommand(expected_revision=1, capabilities=historical)
    assert explicit.capabilities.model_dump() == historical.model_dump()
