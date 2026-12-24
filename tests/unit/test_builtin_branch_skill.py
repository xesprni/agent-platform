"""验证实际安装附件中的分支示例；真实 Compiler/Runner/ZEN，来源仅用计数替身。

这些测试证明示例契约、短路和证据复用，不替代真实网络或投递验收。
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter

from agent_platform.adapters.connectors import ConnectorRegistry, ConnectorResult, FetchRequest
from agent_platform.modules.agents.builtin_skills import ZenJdmSkillTemplate
from agent_platform.modules.changes.component_schemas import PatchCandidateCommand
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError, ExecutionContext


class ExampleSnapshots:
    """保留采集事实并记录访问类型，未选路径不应读取 data 快照。"""

    def __init__(self) -> None:
        self.values: dict[str, JsonObject] = {}
        self.reads: list[str] = []

    async def get(self, key: str) -> JsonObject | None:
        self.reads.append(key)
        return self.values.get(key)

    async def put(self, key: str, value: JsonObject) -> None:
        self.values.setdefault(key, deepcopy(value))


class ExampleSignals:
    """记录后续数据访问，使用与示例声明一致的合成来源时间。"""

    def __init__(self) -> None:
        self.calls = 0

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        self.calls += 1
        assert request.operation.path == "/signals"
        assert request.parameters == {
            "merchant_id": "example-merchant",
            "device_id": "example-device",
        }
        source_time = context.as_of_time.isoformat()
        return ConnectorResult(
            value={
                "recommendation": "REVIEW",
                "event_time": source_time,
                "available_at": source_time,
                "watermark": source_time,
            }
        )


def example_bundle(*, nested: bool = False) -> JsonObject:
    """只读取真实模板附件，避免孤立测试夹具与交付示例漂移。"""
    filename = "branching-nested-policy.json" if nested else "branching-policy.json"
    return TypeAdapter(JsonObject).validate_json(
        next(
            item.content
            for item in ZenJdmSkillTemplate.command().files
            if item.path == f"examples/{filename}"
        )
    )


def example_context() -> ExecutionContext:
    return ExecutionContext(
        tenant_id="skill-example-tenant",
        actor_id="skill-example-actor",
        run_id="skill-example-run",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime(2026, 11, 3, tzinfo=UTC),
        attempt_token="skill-example-attempt",
    )


def example_inputs(*, matched: bool = True, needs_review: bool = False) -> JsonObject:
    return {
        "merchant_id": "example-merchant",
        "device_id": "example-device",
        "needs_review": needs_review,
        "matched": matched,
    }


@pytest.mark.parametrize("matched", [True, False])
async def test_shipped_eligibility_branch_proves_source_call_count(matched: bool) -> None:
    plan = PolicyCompiler().compile_snapshot(example_bundle())
    signals, snapshots = ExampleSignals(), ExampleSnapshots()
    result = await PolicyRunner(ConnectorRegistry({"http": signals})).evaluate(
        plan, example_inputs(matched=matched), example_context(), snapshots
    )
    assert signals.calls == (0 if matched else 1)
    assert result.result == (
        {"decision": "REJECT", "reason": "REVIEW_SIGNAL"}
        if matched
        else {"decision": "REVIEW", "reason": "FOLLOW_UP"}
    )
    trace = {row["node_id"]: row for row in result.trace}
    assert trace["signals"]["status"] == ("SKIPPED" if matched else "OK")
    assert trace["reject"]["status"] == ("OK" if matched else "SKIPPED")
    assert trace["result_merge"]["status"] == "OK"
    assert any(key.startswith("data:") for key in snapshots.reads) is not matched


@pytest.mark.parametrize(
    ("matched", "needs_review", "expected", "source_calls"),
    [
        (True, True, {"decision": "REJECT", "reason": "REVIEW_SIGNAL"}, 0),
        (True, False, {"decision": "REJECT", "reason": "REVIEW_SIGNAL"}, 0),
        (False, True, {"decision": "REVIEW", "reason": "MANUAL_REVIEW"}, 0),
        (False, False, {"decision": "REVIEW", "reason": "FOLLOW_UP"}, 1),
    ],
)
async def test_shipped_nested_branch_selects_only_active_path(
    matched: bool, needs_review: bool, expected: JsonObject, source_calls: int
) -> None:
    signals = ExampleSignals()
    outcome = await PolicyRunner(ConnectorRegistry({"http": signals})).evaluate(
        PolicyCompiler().compile_snapshot(example_bundle(nested=True)),
        example_inputs(matched=matched, needs_review=needs_review),
        example_context(),
        ExampleSnapshots(),
    )
    assert outcome.result == expected and signals.calls == source_calls
    trace = {row["node_id"]: row for row in outcome.trace}
    assert trace["review_branch"]["status"] == ("SKIPPED" if matched else "OK")


@pytest.mark.parametrize("later_condition", ["matched", "1"])
async def test_first_matching_case_never_evaluates_later_condition(later_condition: str) -> None:
    """第二条件同时为真或非布尔，首条命中后都不执行，出口顺序不靠任务速度。"""
    bundle = PolicyCompiler().compile_snapshot(example_bundle()).bundle
    branch = next(node for node in bundle.graph.nodes if node.id == "eligibility_branch")
    merge = next(node for node in bundle.graph.nodes if node.id == "result_merge")
    assert branch.config.branch is not None and merge.config.merge is not None
    branch.config.branch.cases.append(
        branch.config.branch.cases[0].model_copy(
            update={"id": "later", "label": "后续条件", "condition": later_condition}
        )
    )
    reject = next(node for node in bundle.graph.nodes if node.id == "reject")
    bundle.graph.nodes.append(reject.model_copy(deep=True, update={"id": "later_reject"}))
    original_edge = next(edge for edge in bundle.graph.edges if edge.source_case == "blocked")
    bundle.graph.edges.append(
        original_edge.model_copy(update={"target": "later_reject", "source_case": "later"})
    )
    merge.config.merge.cases.append(
        merge.config.merge.cases[0].model_copy(
            update={
                "case_id": "later",
                "bindings": {
                    "decision": "nodes.later_reject.decision",
                    "reason": "nodes.later_reject.reason",
                },
            }
        )
    )
    signals = ExampleSignals()
    outcome = await PolicyRunner(
        ConnectorRegistry({"http": signals})
    ).evaluate(
        PolicyCompiler().compile(bundle), example_inputs(), example_context(), ExampleSnapshots()
    )
    assert outcome.result == {"decision": "REJECT", "reason": "REVIEW_SIGNAL"}
    assert signals.calls == 0
    assert (
        next(row for row in outcome.trace if row["node_id"] == "later_reject")["status"]
        == "SKIPPED"
    )


async def test_shipped_example_replay_skips_uncollected_data() -> None:
    plan = PolicyCompiler().compile_snapshot(example_bundle())
    signals, snapshots = ExampleSignals(), ExampleSnapshots()
    context = example_context()
    first = await PolicyRunner(ConnectorRegistry({"http": signals})).evaluate(
        plan, example_inputs(), context, snapshots
    )
    replay = await PolicyRunner(
        ConnectorRegistry({"http": signals}),
        options=RunnerOptions(replay=True),
    ).evaluate(plan, example_inputs(), context, snapshots)
    assert replay.result == first.result
    assert signals.calls == 0
    assert not any(key.startswith("data:") for key in snapshots.reads)


async def test_changed_replay_path_reports_missing_evidence_without_query() -> None:
    plan = PolicyCompiler().compile_snapshot(example_bundle())
    signals, snapshots = ExampleSignals(), ExampleSnapshots()
    context = example_context()
    await PolicyRunner(ConnectorRegistry({"http": signals})).evaluate(
        plan, example_inputs(), context, snapshots
    )
    changed = plan.bundle
    branch = next(node for node in changed.graph.nodes if node.id == "eligibility_branch")
    assert branch.config.branch is not None
    branch.config.branch.cases[0].condition = "false"
    with pytest.raises(EvaluationError) as caught:
        await PolicyRunner(
            ConnectorRegistry({"http": signals}),
                options=RunnerOptions(replay=True),
        ).evaluate(PolicyCompiler().compile(changed), example_inputs(), context, snapshots)
    assert caught.value.code == "SNAPSHOT_MISSING"
    assert signals.calls == 0


def test_shipped_branch_tool_action_matches_typed_patch_contract() -> None:
    guide = next(
        item.content
        for item in ZenJdmSkillTemplate.command().files
        if item.path == "references/branching.md"
    )
    action = next(
        json.loads(block)
        for block in re.findall(r"```json\n(.*?)\n```", guide, re.DOTALL)
        if '"set_control_flow_version"' in block
    )
    command = PatchCandidateCommand.model_validate(
        {"change_id": "example", "expected_revision": 1, "actions": [action]}
    )
    assert command.actions[0].action == "set_control_flow_version"


def test_example_rejects_cross_branch_result_reference() -> None:
    bundle = PolicyCompiler().compile_snapshot(example_bundle()).bundle
    result = next(node for node in bundle.graph.nodes if node.id == "normal_result")
    result.bindings["other"] = "nodes.reject.decision"
    with pytest.raises(DomainError):
        PolicyCompiler().compile(bundle)
