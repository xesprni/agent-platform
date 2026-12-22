"""仅使用草稿中的纯 JDM 与样例输入预览一个规则集节点。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import Field

from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
from agent_platform.modules.policies.compiler import PolicyCompiler, validate_value
from agent_platform.modules.policies.schemas import (
    NodeConfig,
    NodeKind,
    PolicyBundle,
    PolicyEdge,
    PolicyGraph,
    PolicyNode,
)
from agent_platform.shared.contracts import ExecutionContext
from agent_platform.shared.schemas import JsonObject, StrictModel


class RuleSetPreviewCommand(StrictModel):
    rule_ref: str = Field(min_length=1, max_length=256)
    rules: dict[str, JsonObject] = Field(max_length=256)
    inputs: JsonObject
    input_schema: JsonObject = Field(default_factory=dict)
    output_schema: JsonObject = Field(default_factory=dict)
    when: str | None = None


class RuleSetPreviewResponse(StrictModel):
    skipped: bool = False
    result: JsonObject | None = None


async def preview_ruleset(
    command: RuleSetPreviewCommand, context: ExecutionContext
) -> RuleSetPreviewResponse:
    """复用发布前校验及 ZEN 引擎，且不装配数据连接、投递或运行存储。"""
    config = NodeConfig(
        rule_ref=command.rule_ref,
        input_schema=command.input_schema,
        output_schema=command.output_schema,
        when=command.when,
    )
    bundle = PolicyBundle(
        schema_version=2,
        graph=PolicyGraph(
            nodes=[
                PolicyNode(id="rule", kind=NodeKind.RULESET, config=config),
                PolicyNode(id="output", kind=NodeKind.OUTPUT),
            ],
            edges=[PolicyEdge(source="rule", target="output")],
        ),
        rules=command.rules,
    )
    plan = PolicyCompiler().compile(bundle)
    validate_value(command.inputs, command.input_schema)
    executor = EmbeddedZenExecutor(max_cached_bundles=1)
    if command.when and not await executor.condition(command.when, command.inputs):
        return RuleSetPreviewResponse(skipped=True)
    evaluated = await executor.evaluate(plan, command.rule_ref, command.inputs, context)
    validate_value(evaluated.value, command.output_schema)
    return RuleSetPreviewResponse(result=evaluated.value)


def preview_context(tenant_id: str, actor_id: str) -> ExecutionContext:
    now = datetime.now(UTC)
    return ExecutionContext(
        tenant_id=tenant_id,
        actor_id=actor_id,
        run_id=str(uuid4()),
        deadline=now + timedelta(seconds=5),
        as_of_time=now,
        attempt_token="",
    )
