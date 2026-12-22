"""单节点模拟复用真实 ZEN，并验证输出契约。"""

from pathlib import Path

import pytest
from pydantic import TypeAdapter

from agent_platform.modules.policies.ruleset_preview import (
    RuleSetPreviewCommand,
    preview_context,
    preview_ruleset,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject


@pytest.fixture
def rule_template() -> JsonObject:
    return TypeAdapter(JsonObject).validate_json(
        Path("web/src/features/policies/editors/ruleset-template.json").read_text()
    )


@pytest.mark.asyncio
async def test_preview_uses_real_rules_and_contracts(rule_template: JsonObject) -> None:
    command = RuleSetPreviewCommand(
        rule_ref="sample.json",
        rules={"sample.json": rule_template},
        inputs={"amount": 1500},
        output_schema={"type": "object", "required": ["decision"]},
    )
    context = preview_context("tenant", "editor")
    assert (await preview_ruleset(command, context)).result == {"decision": "REVIEW"}
    assert (
        await preview_ruleset(command.model_copy(update={"when": "amount < 0"}), context)
    ).skipped
    with pytest.raises(DomainError, match="数据不符合类型声明"):
        await preview_ruleset(
            command.model_copy(update={"output_schema": {"required": ["missing"]}}), context
        )
