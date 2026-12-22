"""真实 ZEN 条件与结构化分支编译、短路、失败根因和兼容验证。"""

from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_policy_execution import CountingConnector, MemorySnapshots, data_bundle, execution_context

from agent_platform.adapters.connectors import ConnectorRegistry
from agent_platform.modules.changes.component_document import CandidateDocument
from agent_platform.modules.changes.component_schemas import PatchCandidateCommand
from agent_platform.modules.policies.compiler import PolicyCompiler, content_digest
from agent_platform.modules.policies.schemas import PolicyBundle, PolicyEdge
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import ClassifiedExecutionError, FailureOrigin


def branch_bundle():
    """取数仅由出口控制，与名单命中值无数据绑定，捕捉 request-only 提前执行。"""
    raw = data_bundle()
    raw["graph"] = {
        "control_flow_version": 1,
        "nodes": [
            {
                "id": "gate",
                "kind": "branch",
                "bindings": {"matched": "request.matched"},
                "config": {
                    "branch": {
                        "cases": [{"id": "deny", "label": "命中", "condition": "matched"}],
                        "default_case": {"id": "next", "label": "继续"},
                    }
                },
            },
            {
                "id": "deny",
                "kind": "aggregate",
                "config": {"expressions": {"decision": '"REJECT"'}},
            },
            {
                "id": "data",
                "kind": "data",
                "config": {"operation_ref": "activity"},
                "bindings": {"subject": "request.subject"},
            },
            {
                "id": "allow",
                "kind": "aggregate",
                "bindings": {"count": "nodes.data.count"},
                "config": {
                    "expressions": {"decision": 'count > 5 ? "REVIEW" : "PASS"'},
                    "input_schema": {
                        "properties": {"count": {"type": "integer", "x-feature-unit": "count"}}
                    },
                },
            },
            {
                "id": "join",
                "kind": "merge",
                "config": {
                    "output_schema": {
                        "type": "object",
                        "properties": {"decision": {"type": "string"}},
                        "required": ["decision"],
                    },
                    "merge": {
                        "branch_ref": "gate",
                        "cases": [
                            {"case_id": "deny", "bindings": {"decision": "nodes.deny.decision"}},
                            {"case_id": "next", "bindings": {"decision": "nodes.allow.decision"}},
                        ],
                    },
                },
            },
            {"id": "result", "kind": "output", "bindings": {"decision": "nodes.join.decision"}},
        ],
        "edges": [
            {"source": "gate", "source_case": "deny", "target": "deny"},
            {"source": "gate", "source_case": "next", "target": "data"},
            {"source": "deny", "target": "join"},
            {"source": "allow", "target": "join"},
        ],
    }
    return raw


def node(raw, identifier):
    return next(item for item in raw["graph"]["nodes"] if item["id"] == identifier)


def compile_bundle(raw):
    return PolicyCompiler().compile(PolicyBundle.model_validate(raw))


@pytest.mark.parametrize("matched, expected, calls", [(True, "REJECT", 0), (False, "REVIEW", 1)])
async def test_first_match_short_circuits_request_only_queries(matched, expected, calls):
    connector = CountingConnector()
    snapshots = MemorySnapshots()
    result = await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
        compile_bundle(branch_bundle()),
        {"matched": matched, "subject": "1"},
        execution_context(),
        snapshots,
    )
    trace = {entry["node_id"]: entry for entry in result.trace}
    assert result.result == {"decision": expected}
    assert connector.calls == len(snapshots.values) == calls
    assert trace["gate"]["control_flow"]["selected_case"] == ("deny" if matched else "next")
    if matched:
        for identifier in ("data", "allow"):
            assert trace[identifier]["status"] == "SKIPPED"
            assert trace[identifier]["control_flow"]["reason"] == "BRANCH_NOT_SELECTED"
            assert trace[identifier]["evidence_key"] is None
    assert trace["join"]["status"] == "OK"


async def test_unselected_path_never_resolves_missing_request_input():
    result = await PolicyRunner().evaluate(
        compile_bundle(branch_bundle()),
        {"matched": True},
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": "REJECT"}


async def test_first_match_does_not_evaluate_later_invalid_runtime_condition():
    raw = branch_bundle()
    node(raw, "gate")["config"]["branch"]["cases"].append(
        {"id": "later", "label": "不应求值", "condition": "absent > 0"}
    )
    raw["graph"]["edges"].append({"source": "gate", "source_case": "later", "target": "join"})
    node(raw, "join")["config"]["merge"]["cases"].append(
        {"case_id": "later", "bindings": {"decision": "request.unused"}}
    )
    result = await PolicyRunner().evaluate(
        compile_bundle(raw),
        {"matched": True},
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": "REJECT"}


@pytest.mark.parametrize(
    "expression,code",
    [("1", "CONDITION_TYPE_ERROR"), ("absent > 0", "EXPRESSION_EVALUATION_ERROR")],
)
async def test_invalid_condition_is_failure_not_default_even_with_optional_controls(
    expression, code
):
    raw = branch_bundle()
    node(raw, "gate")["config"]["branch"]["cases"][0]["condition"] = expression
    node(raw, "gate")["config"]["quality"] = {"required": False}
    node(raw, "join")["config"]["quality"] = {"required": False}
    connector = CountingConnector()
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
            compile_bundle(raw),
            {"matched": False, "subject": "1"},
            execution_context(),
            MemorySnapshots(),
        )
    assert error.value.code == code
    assert connector.calls == 0
    assert (
        next(item for item in error.value.trace if item["node_id"] == "join")["control_flow"][
            "reason"
        ]
        == "BRANCH_UNAVAILABLE"
    )


async def test_selected_path_failure_keeps_original_origin_and_error():
    class RevokedConnector(CountingConnector):
        async def fetch(self, request, context):
            self.calls += 1
            raise ClassifiedExecutionError(
                DomainError("FORBIDDEN", "权限撤销"), FailureOrigin.AUTHORIZATION
            )

    connector = RevokedConnector()
    raw = branch_bundle()
    node(raw, "join")["config"]["quality"] = {"required": False}
    raw["operations"]["activity"]["quality"]["required"] = False
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
            compile_bundle(raw),
            {"matched": False, "subject": "1"},
            execution_context(),
            MemorySnapshots(),
        )
    assert error.value.code == "FORBIDDEN"
    assert error.value.origin == FailureOrigin.AUTHORIZATION


async def test_replay_short_circuit_needs_no_unselected_evidence_and_never_fetches():
    connector = CountingConnector()
    runner = PolicyRunner(
        ConnectorRegistry({"doris": connector}), options=RunnerOptions(replay=True)
    )
    plan = compile_bundle(branch_bundle())
    result = await runner.evaluate(plan, {"matched": True}, execution_context(), MemorySnapshots())
    assert result.result == {"decision": "REJECT"}
    with pytest.raises(EvaluationError) as error:
        await runner.evaluate(
            plan, {"matched": False, "subject": "1"}, execution_context(), MemorySnapshots()
        )
    assert error.value.code == "SNAPSHOT_MISSING" and connector.calls == 0


async def test_retry_uses_fixed_query_snapshot():
    connector = CountingConnector()
    runner = PolicyRunner(ConnectorRegistry({"doris": connector}))
    plan = compile_bundle(branch_bundle())
    snapshots = MemorySnapshots()
    context = execution_context()
    inputs = {"matched": False, "subject": "1"}
    original = await runner.evaluate(plan, inputs, context, snapshots)
    replay = await runner.evaluate(plan, inputs, context, snapshots)
    assert original.result == replay.result and connector.calls == 1


def nested_bundle():
    raw = branch_bundle()
    raw["graph"]["nodes"].extend(
        [
            {
                "id": "inner",
                "kind": "branch",
                "bindings": {"check": "request.check"},
                "config": {
                    "branch": {
                        "cases": [{"id": "query", "label": "查询", "condition": "check"}],
                        "default_case": {"id": "skip", "label": "人工"},
                    }
                },
            },
            {
                "id": "manual",
                "kind": "aggregate",
                "config": {"expressions": {"decision": '"MANUAL"'}},
            },
            {
                "id": "inner_join",
                "kind": "merge",
                "config": {
                    "merge": {
                        "branch_ref": "inner",
                        "cases": [
                            {"case_id": "query", "bindings": {"decision": "nodes.allow.decision"}},
                            {"case_id": "skip", "bindings": {"decision": "nodes.manual.decision"}},
                        ],
                    }
                },
            },
        ]
    )
    for edge in raw["graph"]["edges"]:
        if edge["source"] == "gate" and edge["target"] == "data":
            edge["target"] = "inner"
        if edge["source"] == "allow":
            edge["target"] = "inner_join"
    raw["graph"]["edges"].extend(
        [
            {"source": "inner", "source_case": "query", "target": "data"},
            {"source": "inner", "source_case": "skip", "target": "manual"},
            {"source": "manual", "target": "inner_join"},
            {"source": "inner_join", "target": "join"},
        ]
    )
    node(raw, "join")["config"]["merge"]["cases"][1]["bindings"]["decision"] = (
        "nodes.inner_join.decision"
    )
    return raw


@pytest.mark.parametrize(
    "inputs,expected,calls",
    [
        ({"matched": True}, "REJECT", 0),
        ({"matched": False, "check": False}, "MANUAL", 0),
        ({"matched": False, "check": True, "subject": "1"}, "REVIEW", 1),
    ],
)
async def test_nested_branch_skips_entire_inner_region_before_binding(inputs, expected, calls):
    connector = CountingConnector()
    result = await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
        compile_bundle(nested_bundle()),
        inputs,
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": expected} and connector.calls == calls


@pytest.mark.parametrize(
    "inputs,expected,calls",
    [
        ({"matched": True}, "REJECT", 0),
        ({"matched": False, "check": False}, "MANUAL", 0),
        ({"matched": False, "check": True, "subject": "1"}, "REVIEW", 1),
    ],
)
async def test_nested_execution_is_independent_of_saved_node_and_edge_order(
    inputs, expected, calls
):
    raw = nested_bundle()
    raw["graph"]["nodes"].reverse()
    raw["graph"]["edges"].reverse()
    connector = CountingConnector()
    snapshots = MemorySnapshots()
    result = await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
        compile_bundle(raw), inputs, execution_context(), snapshots
    )
    assert result.result == {"decision": expected}
    assert connector.calls == len(snapshots.values) == calls


def test_path_cannot_consume_query_outside_region_without_common_ancestor():
    raw = branch_bundle()
    for edge in raw["graph"]["edges"]:
        if edge["source"] == "gate" and edge["source_case"] == "next":
            edge["target"] = "allow"
    # data 仍是 allow 的输入，但已不是受控路径，也不是 gate 的公共上游。
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == "BRANCH_ENTRY_INVALID"


async def test_empty_paths_with_same_edge_endpoints_have_distinct_selection():
    raw = branch_bundle()
    raw["graph"]["nodes"] = [node(raw, name) for name in ("gate", "join", "result")]
    raw["graph"]["edges"] = [
        {"source": "gate", "source_case": case, "target": "join"} for case in ("deny", "next")
    ]
    for case in node(raw, "join")["config"]["merge"]["cases"]:
        case["bindings"] = {"decision": f"request.{case['case_id']}"}
    runner = PolicyRunner()
    result = await runner.evaluate(
        compile_bundle(raw),
        {"matched": True, "deny": "REJECT"},
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": "REJECT"}
    document = CandidateDocument(raw)
    document.remove_edge(PolicyEdge(source="gate", target="join", source_case="deny"))
    assert document.bundle["graph"]["edges"] == [
        {"source": "gate", "target": "join", "source_case": "next"}
    ]


@pytest.mark.parametrize(
    "mutation,code",
    [
        (lambda raw: raw["graph"].pop("control_flow_version"), "CONTROL_FLOW_VERSION_REQUIRED"),
        (lambda raw: raw["graph"]["edges"][0].pop("source_case"), "BRANCH_EDGE_INVALID"),
        (
            lambda raw: raw["graph"]["edges"][0].update(source_case="missing"),
            "BRANCH_OUTLETS_INVALID",
        ),
        (lambda raw: node(raw, "gate")["config"].update(when="false"), "CONTROL_CONFIG_CONFLICT"),
        (
            lambda raw: node(raw, "gate")["config"]["branch"]["default_case"].update(id="deny"),
            "DUPLICATE_BRANCH_CASE",
        ),
        (
            lambda raw: node(raw, "join")["config"]["merge"]["cases"][1].update(case_id="deny"),
            "MERGE_CASES_INVALID",
        ),
        (
            lambda raw: node(raw, "join")["config"]["merge"]["cases"][0].update(bindings={}),
            "MISSING_BINDING",
        ),
        (
            lambda raw: node(raw, "deny").update(bindings={"other": "nodes.allow.decision"}),
            "BRANCH_PATH_OVERLAP",
        ),
        (
            lambda raw: node(raw, "join")["config"]["merge"]["cases"][0].update(
                bindings={"decision": "nodes.allow.decision"}
            ),
            "BRANCH_CROSS_REFERENCE",
        ),
        (
            lambda raw: node(raw, "data").update(bindings={"subject": "nodes.join.decision"}),
            "CYCLIC_GRAPH",
        ),
        (
            lambda raw: raw["graph"]["edges"].append({"source": "deny", "target": "result"}),
            "BRANCH_PATH_ESCAPE",
        ),
    ],
)
def test_compiler_rejects_invalid_control_configuration(mutation, code):
    raw = branch_bundle()
    mutation(raw)
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == code


@pytest.mark.parametrize("value", [True, 1.0, "1", 0, 2])
def test_control_version_requires_exact_integer(value):
    raw = branch_bundle()
    raw["graph"]["control_flow_version"] = value
    with pytest.raises(ValidationError):
        PolicyBundle.model_validate(raw)


def test_merge_feature_unit_validation_checks_every_candidate():
    raw = branch_bundle()
    node(raw, "join")["config"]["merge"]["cases"][1]["bindings"]["decision"] = "nodes.data.count"
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == "FEATURE_UNIT_MISMATCH"


def test_merge_input_schema_requires_fields_before_execution():
    raw = branch_bundle()
    node(raw, "join")["config"]["input_schema"] = {
        "type": "object",
        "required": ["missing"],
        "properties": {"missing": {"type": "string"}},
    }
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == "MISSING_BINDING"


@pytest.mark.parametrize(
    "source_type,code",
    [
        ("integer", "BINDING_TYPE_MISMATCH"),
        (["string", "null"], "BINDING_NULLABILITY_MISMATCH"),
    ],
)
def test_merge_input_schema_checks_even_later_candidates(source_type, code):
    raw = branch_bundle()
    node(raw, "allow")["config"]["output_schema"] = {
        "properties": {"decision": {"type": source_type}}
    }
    node(raw, "join")["config"]["input_schema"] = {"properties": {"decision": {"type": "string"}}}
    # 输出允许这些候选类型，拒绝必须来自输入 Schema 的独立检查。
    node(raw, "join")["config"]["output_schema"] = {}
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == code


@pytest.mark.parametrize("input_schema", [{}, {"properties": {"decision": {"type": "integer"}}}])
def test_merge_input_schema_does_not_require_duplicate_feature_units(input_schema):
    raw = branch_bundle()
    node(raw, "join")["config"]["merge"]["cases"][1]["bindings"]["decision"] = "nodes.data.count"
    node(raw, "join")["config"]["input_schema"] = input_schema
    unit_schema = {"properties": {"decision": {"type": "integer", "x-feature-unit": "count"}}}
    node(raw, "join")["config"]["output_schema"] = unit_schema
    node(raw, "result")["config"] = {"input_schema": unit_schema}
    compile_bundle(raw)


def test_legacy_serialization_digest_is_not_changed_by_control_defaults():
    import json

    raw = json.loads(Path("tests/fixtures/policy_bundle.json").read_text())
    original = PolicyBundle.model_validate(raw).model_dump(mode="json")
    assert "control_flow_version" not in original["graph"]
    assert all(
        "branch" not in node["config"] and "merge" not in node["config"]
        for node in original["graph"]["nodes"]
    )
    assert all("source_case" not in edge for edge in original["graph"]["edges"])
    plan = PolicyCompiler().compile_snapshot(raw, content_digest(raw))
    assert plan.bundle_digest == content_digest(raw)
    assert plan.control_flow.regions == ()


def test_node_delete_checks_merge_mapping_and_branch_reference():
    raw = branch_bundle()
    for identifier, expected in [("gate", "branch_ref"), ("deny", "config.merge.cases")]:
        document = CandidateDocument(deepcopy(raw))
        document.remove_node(identifier)
        with pytest.raises(DomainError) as error:
            document.require_no_new_dangling()
        assert expected in error.value.message


def test_control_version_action_is_available_to_existing_candidate_tool():
    command = PatchCandidateCommand.model_validate(
        {
            "change_id": "candidate",
            "expected_revision": 1,
            "actions": [{"action": "set_control_flow_version", "value": 1}],
        }
    )
    assert command.actions[0].action == "set_control_flow_version"


@pytest.mark.parametrize(
    "matched,origin", [(True, FailureOrigin.INPUT), (False, FailureOrigin.EXECUTION)]
)
async def test_merge_validation_uses_selected_bindings_for_failure_origin(matched, origin):
    raw = branch_bundle()
    node(raw, "join")["config"]["input_schema"] = {"properties": {"decision": {"const": "NEVER"}}}
    node(raw, "join")["config"]["merge"]["cases"][0]["bindings"] = {"decision": "request.direct"}
    connector = CountingConnector()
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
            compile_bundle(raw),
            {"matched": matched, "direct": "REJECT", "subject": "1"},
            execution_context(),
            MemorySnapshots(),
        )
    assert error.value.code == "TYPE_MISMATCH" and error.value.origin == origin


async def test_selected_legacy_when_skip_still_rejects_missing_result():
    raw = branch_bundle()
    node(raw, "deny")["config"]["when"] = "false"
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner().evaluate(
            compile_bundle(raw), {"matched": True}, execution_context(), MemorySnapshots()
        )
    assert error.value.code == "UPSTREAM_UNAVAILABLE"


async def test_same_true_conditions_choose_order_not_completion_time():
    raw = branch_bundle()
    cases = node(raw, "gate")["config"]["branch"]["cases"]
    cases.insert(0, {"id": "first", "label": "先匹配", "condition": "matched"})
    raw["graph"]["edges"].append({"source": "gate", "source_case": "first", "target": "join"})
    node(raw, "join")["config"]["merge"]["cases"].append(
        {"case_id": "first", "bindings": {"decision": "request.direct"}}
    )
    runner = PolicyRunner()
    inputs = {"matched": True, "direct": "FIRST"}
    first = await runner.evaluate(
        compile_bundle(raw), inputs, execution_context(), MemorySnapshots()
    )
    assert first.result == {"decision": "FIRST"}
    cases.reverse()
    reordered = await runner.evaluate(
        compile_bundle(raw), inputs, execution_context(), MemorySnapshots()
    )
    assert reordered.result == {"decision": "REJECT"}


@pytest.mark.parametrize("bad", [True, 1.0, "1"])
def test_control_action_cannot_coerce_version(bad):
    with pytest.raises(ValidationError):
        PatchCandidateCommand.model_validate(
            {
                "change_id": "candidate",
                "expected_revision": 1,
                "actions": [{"action": "set_control_flow_version", "value": bad}],
            }
        )


async def test_sequential_branches_reuse_previous_merged_result():
    raw = branch_bundle()
    raw["graph"]["nodes"].extend(
        [
            {
                "id": "second",
                "kind": "branch",
                "bindings": {"decision": "nodes.join.decision"},
                "config": {
                    "branch": {
                        "cases": [
                            {"id": "keep", "label": "拒绝不变", "condition": 'decision == "REJECT"'}
                        ],
                        "default_case": {"id": "change", "label": "转人工"},
                    }
                },
            },
            {
                "id": "manual",
                "kind": "aggregate",
                "config": {"expressions": {"decision": '"MANUAL"'}},
            },
            {
                "id": "second_join",
                "kind": "merge",
                "config": {
                    "merge": {
                        "branch_ref": "second",
                        "cases": [
                            {"case_id": "keep", "bindings": {"decision": "nodes.join.decision"}},
                            {
                                "case_id": "change",
                                "bindings": {"decision": "nodes.manual.decision"},
                            },
                        ],
                    }
                },
            },
        ]
    )
    raw["graph"]["edges"].extend(
        [
            {"source": "second", "source_case": "keep", "target": "second_join"},
            {"source": "second", "source_case": "change", "target": "manual"},
            {"source": "manual", "target": "second_join"},
        ]
    )
    node(raw, "result")["bindings"]["decision"] = "nodes.second_join.decision"
    connector = CountingConnector()
    runner = PolicyRunner(
        ConnectorRegistry({"doris": connector}), options=RunnerOptions(max_concurrency=1)
    )
    plan = compile_bundle(raw)
    deny = await runner.evaluate(plan, {"matched": True}, execution_context(), MemorySnapshots())
    manual = await runner.evaluate(
        plan, {"matched": False, "subject": "1"}, execution_context(), MemorySnapshots()
    )
    assert deny.result == {"decision": "REJECT"} and manual.result == {"decision": "MANUAL"}
    assert connector.calls == 1


async def test_parallel_selected_path_reuses_one_fixed_query():
    raw = branch_bundle()
    second = deepcopy(node(raw, "data"))
    second["id"] = "data_other"
    raw["graph"]["nodes"].extend(
        [
            {"id": "entry", "kind": "context"},
            second,
        ]
    )
    raw["graph"]["edges"][1]["target"] = "entry"
    raw["graph"]["edges"].extend(
        [
            {"source": "entry", "target": "data"},
            {"source": "entry", "target": "data_other"},
        ]
    )
    node(raw, "allow")["bindings"]["other"] = "nodes.data_other.count"
    node(raw, "allow")["config"]["input_schema"]["properties"]["other"] = {
        "type": "integer",
        "x-feature-unit": "count",
    }
    node(raw, "allow")["config"]["expressions"]["decision"] = (
        'count + other > 10 ? "REVIEW" : "PASS"'
    )
    connector = CountingConnector()
    result = await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
        compile_bundle(raw),
        {"matched": False, "subject": "1"},
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": "REVIEW"} and connector.calls == 1


async def test_selected_path_deadline_cancels_io_and_cannot_deadlock_merge():
    import asyncio
    from datetime import UTC, datetime, timedelta

    class SlowConnector(CountingConnector):
        stopped = False

        async def fetch(self, request, context):
            self.calls += 1
            try:
                await asyncio.sleep(10)
            finally:
                self.stopped = True

    connector = SlowConnector()
    execution = execution_context()
    execution = execution.__class__(
        **{**execution.__dict__, "deadline": datetime.now(UTC) + timedelta(milliseconds=60)}
    )
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
            compile_bundle(branch_bundle()),
            {"matched": False, "subject": "1"},
            execution,
            MemorySnapshots(),
        )
    assert error.value.code == "DEADLINE_EXCEEDED"
    assert connector.calls == 1 and connector.stopped


def test_merged_nullable_output_cannot_hide_nullability_from_consumer():
    raw = branch_bundle()
    node(raw, "join")["config"]["output_schema"]["properties"]["decision"]["type"] = [
        "string",
        "null",
    ]
    node(raw, "result")["config"] = {
        "input_schema": {"properties": {"decision": {"type": "string"}}}
    }
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == "BINDING_NULLABILITY_MISMATCH"


def test_legacy_feature_to_list_binding_is_retired():
    import json

    raw = json.loads(Path("tests/fixtures/list_policy_bundle.json").read_text())
    raw["graph"]["nodes"].insert(
        0,
        {
            "id": "merchant",
            "kind": "feature",
            "config": {
                "expressions": {"identifier": '"merchant-1"'},
                "features": {
                    "identifier": {
                        "value_schema": {"type": "string"},
                        "unit": "merchant_id",
                        "window": {"kind": "none"},
                        "missing": "fail",
                        "freshness": {"kind": "not_applicable"},
                        "temporal": {"kind": "constant"},
                    }
                },
            },
        },
    )
    node(raw, "membership")["bindings"]["merchant_id"] = "nodes.merchant.identifier"
    with pytest.raises(DomainError) as error:
        compile_bundle(raw)
    assert error.value.code == "LIST_FEATURE_REMOVED"


@pytest.mark.parametrize(
    "kind", ["branch", "when", "missing_branch", "mismatch", "unavailable", "legacy"]
)
def test_replay_coverage_only_excludes_verified_unselected_path(kind):
    from agent_platform.modules.runs.replay_coverage import replay_coverage

    raw = branch_bundle()
    trace = [
        {
            "node_id": "gate",
            "status": "OK",
            "control_flow": {"branch_id": "gate", "selected_case": "deny"},
        },
        {
            "node_id": "data",
            "status": "SKIPPED",
            "control_flow": {
                "branch_id": "gate",
                "selected_case": "deny",
                "reason": "BRANCH_NOT_SELECTED",
            },
        },
    ]
    if kind == "when":
        trace[1].pop("control_flow")
    elif kind == "missing_branch":
        trace.pop(0)
    elif kind == "mismatch":
        trace[1]["control_flow"]["selected_case"] = "next"
    elif kind == "unavailable":
        trace[0]["status"] = "ERROR"
        trace[1]["control_flow"]["reason"] = "BRANCH_UNAVAILABLE"
    elif kind == "legacy":
        raw["graph"].pop("control_flow_version")
    coverage = replay_coverage(raw, trace)
    assert coverage.required == (0 if kind == "branch" else 1)
    assert coverage.status == ("NOT_APPLICABLE" if kind == "branch" else "INCOMPLETE")


def test_replay_coverage_keeps_legacy_review_scope_explicit():
    from agent_platform.modules.runs.replay_coverage import replay_coverage

    raw = {"graph": {"nodes": [{"id": "list", "kind": "list_lookup"}]}}
    assert replay_coverage(raw, [], include_lists=False).status == "NOT_APPLICABLE"
    assert replay_coverage(raw, []).status == "INCOMPLETE"
    assert replay_coverage(raw, [{"node_id": "list", "status": "OK"}]).status == "COMPLETE"
