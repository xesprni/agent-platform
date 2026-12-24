"""v2 契约的真实表达式执行与时间/质量边界，不用序列化镜像替代行为验证。"""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_policy_execution import (
    CountingConnector,
    MemorySnapshots,
    execution_context,
    sample_bundle,
)

from agent_platform.adapters.connectors import ConnectorRegistry
from agent_platform.modules.policies.compiler import PolicyCompiler, content_digest
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError


def feature_definition(*, derived=False):
    """整数计数、明确单位、严格来源时间；不替应用提供猜测默认值。"""
    return {
        "value_schema": {"type": "integer", "minimum": 0},
        "unit": "count",
        "window": {"kind": "none"},
        "missing": "fail",
        "freshness": {"kind": "bounded", "max_age_seconds": 60},
        "temporal": {"kind": "derived", "from_bindings": ["count"]}
        if derived
        else {
            "kind": "source",
            "event_time_path": "event",
            "available_at_path": "available",
            "watermark_path": "watermark",
        },
    }


def feature_bundle():
    raw = sample_bundle()
    raw["schema_version"] = 2
    raw["input_schema"] = {}
    raw["graph"]["nodes"] = [
        {"id": "data", "kind": "data", "config": {"operation_ref": "lookup"}},
        {
            "id": "feature",
            "kind": "feature",
            "bindings": {"count": "nodes.data.count"},
            "config": {
                "expressions": {"amount": "count * 2"},
                "features": {"amount": feature_definition(derived=True)},
                "input_schema": {
                    "type": "object",
                    "properties": {"count": {"type": "integer", "x-feature-unit": "count"}},
                },
            },
        },
        {
            "id": "review",
            "kind": "ruleset",
            "bindings": {"amount": "nodes.feature.amount"},
            "config": {
                "rule_ref": "review.json",
                "input_schema": {
                    "type": "object",
                    "properties": {"amount": {"type": "number", "x-feature-unit": "count"}},
                },
            },
        },
        {"id": "result", "kind": "output", "bindings": {"decision": "nodes.review.decision"}},
    ]
    raw["graph"]["edges"] = []
    raw["operations"] = {
        "lookup": {
            "connection_ref": "source",
            "path": "/metrics",
            "outputs": {"count": "count"},
            "features": {"count": feature_definition()},
        }
    }
    raw["connections"] = {
        "source": {
            "id": "local",
            "revision": 1,
            "kind": "http",
            "config": {"base_url": "http://127.0.0.1:1"},
        }
    }
    return raw


def feature_response(context=None, value=60):
    as_of = (context or execution_context()).as_of_time
    return {
        "count": value,
        "event": as_of.isoformat(),
        "available": as_of.isoformat(),
        "watermark": as_of.isoformat(),
    }


def rolling(raw):
    definition = raw["operations"]["lookup"]["features"]["count"]
    definition["window"] = {"kind": "rolling", "duration_seconds": 3600, "end_offset_seconds": 30}
    definition["temporal"].update(window_start_path="start", window_end_path="end")
    raw["operations"]["lookup"]["time_parameters"] = {
        "start": {"feature": "count", "value": "window_start"},
        "end": {"feature": "count", "value": "window_end"},
    }
    raw["graph"]["nodes"][1]["config"]["features"]["amount"]["window"] = deepcopy(
        definition["window"]
    )
    return raw


@pytest.mark.asyncio
async def test_v2_fixed_candidate_replay_keeps_source_identity_and_no_fetch():
    original = feature_bundle()
    connector = CountingConnector(feature_response())
    store = MemorySnapshots()
    plan = PolicyCompiler().compile_snapshot(original)
    first = await PolicyRunner(ConnectorRegistry({"http": connector})).evaluate(
        plan, {}, execution_context(), store
    )
    assert first.result == {"decision": "REVIEW"}
    saved = deepcopy(store.values)
    candidate = deepcopy(original)
    candidate["rules"]["review.json"]["nodes"][1]["content"]["expressions"][0]["value"] = (
        'amount > 200 ? "REVIEW" : "PASS"'
    )
    changed = PolicyCompiler().compile_snapshot(candidate)
    assert changed.bundle_digest != plan.bundle_digest
    result = await PolicyRunner(
        ConnectorRegistry({"http": connector}), options=RunnerOptions(replay=True)
    ).evaluate(changed, {}, execution_context(), store)
    assert result.result == {"decision": "PASS"} and connector.calls == 1
    assert store.values == saved
    assert result.trace[0]["field_evidence"]["count"]["definition_ref"][
        "bundle_digest"
    ] == content_digest(original)
    candidate["operations"]["lookup"]["features"]["count"]["freshness"]["max_age_seconds"] = 61
    with pytest.raises(EvaluationError) as missing:
        await PolicyRunner(
            ConnectorRegistry({"http": connector}), options=RunnerOptions(replay=True)
        ).evaluate(PolicyCompiler().compile_snapshot(candidate), {}, execution_context(), store)
    assert missing.value.code == "SNAPSHOT_MISSING" and connector.calls == 1


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda b: b["operations"]["lookup"].update(features={}), "FEATURE_DECLARATION_MISSING"),
        (
            lambda b: b["operations"]["lookup"].update(output_schema={"type": "object"}),
            "FEATURE_SCHEMA_CONFLICT",
        ),
        (
            lambda b: b["graph"]["nodes"][1]["config"]["input_schema"]["properties"][
                "count"
            ].update({"x-feature-unit": "CNY"}),
            "FEATURE_UNIT_MISMATCH",
        ),
        (
            lambda b: b["operations"]["lookup"]["features"]["count"].update(missing="allow_null"),
            "FEATURE_NULLABILITY_MISMATCH",
        ),
        (lambda b: b.update(schema_version=1), "POLICY_CONTRACT_UNSUPPORTED"),
    ],
)
def test_compile_rejects_incomplete_and_conflicting_contracts(mutation, code):
    raw = feature_bundle()
    mutation(raw)
    with pytest.raises(DomainError) as rejected:
        PolicyCompiler().compile_snapshot(raw)
    assert rejected.value.code == code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("count", None, "FEATURE_MISSING"),
        ("count", "60", "FEATURE_TYPE_MISMATCH"),
        ("available", "2026-10-23T00:00:00.000001Z", "FEATURE_NOT_YET_AVAILABLE"),
        ("watermark", "2026-10-22T23:58:59.999999Z", "FEATURE_STALE"),
        ("watermark", "2026-10-23T00:00:00.000001Z", "FEATURE_TIME_INVALID"),
        ("event", "2026-10-23T00:00:00", "FEATURE_TIME_INVALID"),
        ("event", "2026-02-30T00:00:00Z", "FEATURE_TIME_INVALID"),
    ],
)
async def test_runtime_temporal_and_type_failures_are_persisted(field, value, code):
    response = feature_response()
    response[field] = value
    snapshots = MemorySnapshots()
    with pytest.raises(EvaluationError) as failed:
        await PolicyRunner(ConnectorRegistry({"http": CountingConnector(response)})).evaluate(
            PolicyCompiler().compile_snapshot(feature_bundle()), {}, execution_context(), snapshots
        )
    assert failed.value.code == code
    envelope = next(iter(snapshots.values.values()))
    assert envelope["field_evidence"]["count"]["reason_code"] == code
    assert envelope["field_evidence"]["count"]["consumable"] is False


@pytest.mark.asyncio
async def test_zero_is_valid_and_freshness_threshold_is_inclusive():
    response = feature_response(value=0)
    response["watermark"] = "2026-10-22T23:59:00Z"
    result = await PolicyRunner(ConnectorRegistry({"http": CountingConnector(response)})).evaluate(
        PolicyCompiler().compile_snapshot(feature_bundle()),
        {},
        execution_context(),
        MemorySnapshots(),
    )
    assert result.result == {"decision": "PASS"}
    assert result.trace[0]["output"]["count"] == 0
    assert result.trace[1]["field_evidence"]["amount"]["source_watermark"] == "2026-10-22T23:59:00Z"


@pytest.mark.asyncio
async def test_rolling_offset_reaches_source_and_rejects_incomplete_watermark():
    context = execution_context()
    response = feature_response()
    response.update(
        start=(context.as_of_time - timedelta(seconds=3630)).isoformat(),
        end=(context.as_of_time - timedelta(seconds=30)).isoformat(),
    )
    response["watermark"] = response["end"]

    class Source(CountingConnector):
        async def fetch(self, request, ctx):
            assert request.parameters == {"start": response["start"], "end": response["end"]}
            return await super().fetch(request, ctx)

    runner = PolicyRunner(ConnectorRegistry({"http": Source(response)}))
    plan = PolicyCompiler().compile_snapshot(rolling(feature_bundle()))
    good = await runner.evaluate(plan, {}, context, MemorySnapshots())
    assert good.trace[1]["field_evidence"]["amount"]["window_end"] == "2026-10-22T23:59:30Z"
    response["watermark"] = (context.as_of_time - timedelta(seconds=31)).isoformat()
    with pytest.raises(EvaluationError) as failed:
        await runner.evaluate(plan, {}, context, MemorySnapshots())
    assert failed.value.code == "FEATURE_WINDOW_INCOMPLETE"


@pytest.mark.asyncio
async def test_nullable_missing_does_not_silently_become_zero_or_hide_type_errors():
    raw = feature_bundle()
    raw["graph"]["nodes"] = [
        raw["graph"]["nodes"][0],
        {
            "id": "result",
            "kind": "output",
            "bindings": {"count": "nodes.data.count"},
            "config": {
                "input_schema": {
                    "properties": {
                        "count": {"type": ["integer", "null"], "x-feature-unit": "count"}
                    }
                }
            },
        },
    ]
    raw["output_schema"] = {}
    raw["operations"]["lookup"]["features"]["count"]["missing"] = "allow_null"
    plan = PolicyCompiler().compile_snapshot(raw)
    result = await PolicyRunner(
        ConnectorRegistry({"http": CountingConnector(feature_response(value=None))})
    ).evaluate(plan, {}, execution_context(), MemorySnapshots())
    assert result.result == {"count": None}
    evidence = result.trace[0]["field_evidence"]["count"]
    assert (
        evidence["status"] == "MISSING"
        and evidence["degraded"]
        and evidence["available_at"] == "2026-10-23T00:00:00Z"
    )
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(
            ConnectorRegistry({"http": CountingConnector(feature_response(value="invalid"))})
        ).evaluate(plan, {}, execution_context(), MemorySnapshots())
    assert error.value.code == "FEATURE_TYPE_MISMATCH"


def test_generated_nullable_schema_preserves_local_reference_scope():
    from agent_platform.modules.policies.compiler import validate_value
    from agent_platform.modules.policies.feature_contracts import (
        FeatureDefinition,
        feature_output_schema,
    )

    definition = feature_definition()
    definition["missing"] = "allow_null"
    definition["value_schema"] = {
        "type": "integer",
        "$defs": {"positive": {"minimum": 2}},
        "$ref": "#/$defs/positive",
    }
    schema = feature_output_schema({"count": FeatureDefinition.model_validate(definition)})
    validate_value({"count": None}, schema)
    validate_value({"count": 2}, schema)
    with pytest.raises(DomainError):
        validate_value({"count": 1}, schema)


def test_trusted_window_parameters_cannot_be_shadowed_or_quoted_as_sql_literals():
    raw = rolling(feature_bundle())
    raw["graph"]["nodes"][0]["bindings"] = {"start": "request.start"}
    with pytest.raises(DomainError) as shadowed:
        PolicyCompiler().compile_snapshot(raw)
    assert shadowed.value.code == "FEATURE_TIME_PARAMETER_CONFLICT"
    raw["graph"]["nodes"][0]["bindings"] = {}
    raw["connections"]["source"] = {
        "id": "local",
        "revision": 1,
        "kind": "sql",
        "config": {"host": "127.0.0.1", "database": "synthetic"},
    }
    raw["operations"]["lookup"]["query"] = "SELECT ':start' AS start, ':end' AS end"
    with pytest.raises(DomainError) as quoted:
        PolicyCompiler().compile_snapshot(raw)
    assert quoted.value.code == "FEATURE_TIME_PARAMETER_UNUSED"
    raw["operations"]["lookup"]["query"] = "SELECT :start AS start, :end AS end"
    PolicyCompiler().compile_snapshot(raw)


@pytest.mark.asyncio
async def test_source_window_mismatch_and_derived_window_relabel_are_rejected():
    raw = rolling(feature_bundle())
    context = execution_context()
    response = feature_response()
    response.update(
        start=(context.as_of_time - timedelta(seconds=3630)).isoformat(),
        end=(context.as_of_time - timedelta(seconds=30)).isoformat(),
    )
    response["end"] = (context.as_of_time - timedelta(seconds=29)).isoformat()
    with pytest.raises(EvaluationError) as mismatch:
        await PolicyRunner(ConnectorRegistry({"http": CountingConnector(response)})).evaluate(
            PolicyCompiler().compile_snapshot(raw), {}, context, MemorySnapshots()
        )
    assert mismatch.value.code == "FEATURE_WINDOW_MISMATCH"
    wrong = mismatch.value.trace[0]["field_evidence"]["count"]
    assert wrong["window_end"] == "2026-10-22T23:59:31Z"
    assert wrong["expected_window_end"] == "2026-10-22T23:59:30Z"
    response["end"] = (context.as_of_time - timedelta(seconds=30)).isoformat()
    raw["graph"]["nodes"][1]["config"]["features"]["amount"]["window"]["duration_seconds"] = 7200
    with pytest.raises(EvaluationError) as relabeled:
        await PolicyRunner(ConnectorRegistry({"http": CountingConnector(response)})).evaluate(
            PolicyCompiler().compile_snapshot(raw), {}, context, MemorySnapshots()
        )
    assert relabeled.value.code == "FEATURE_WINDOW_INCOMPATIBLE"


@pytest.mark.asyncio
async def test_feature_evidence_component_mismatch_never_refetches():
    plan = PolicyCompiler().compile_snapshot(feature_bundle())
    store = MemorySnapshots()
    source = CountingConnector(feature_response())
    runner = PolicyRunner(ConnectorRegistry({"http": source}))
    await runner.evaluate(plan, {}, execution_context(), store)
    next(iter(store.values.values()))["connection_digest"] = "wrong"
    with pytest.raises(EvaluationError) as rejected:
        await runner.evaluate(plan, {}, execution_context(), store)
    assert rejected.value.code == "FEATURE_EVIDENCE_MISMATCH" and source.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("available", "2026-10-23T00:00:00.000001Z", "FEATURE_NOT_YET_AVAILABLE"),
        ("watermark", "2026-10-22T23:58:59Z", "FEATURE_STALE"),
        ("watermark", None, "FEATURE_TIME_UNKNOWN"),
    ],
)
async def test_allow_null_still_requires_valid_absence_time_evidence(field, value, code):
    raw = feature_bundle()
    raw["operations"]["lookup"]["features"]["count"]["missing"] = "allow_null"
    raw["graph"]["nodes"][1]["config"]["input_schema"]["properties"]["count"]["type"] = [
        "integer",
        "null",
    ]
    response = feature_response(value=None)
    if value is None:
        del response[field]
    else:
        response[field] = value
    with pytest.raises(EvaluationError) as failed:
        await PolicyRunner(ConnectorRegistry({"http": CountingConnector(response)})).evaluate(
            PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots()
        )
    assert failed.value.code == code
    evidence = failed.value.trace[0]["field_evidence"]["count"]
    assert not evidence["consumable"] and failed.value.trace[0]["output"]["count"] is None


@pytest.mark.asyncio
async def test_node_metrics_use_bounded_kind_quality_labels_and_seconds():
    from agent_platform.shared.observability.contracts import MetricName, NodeLabels, Observation

    class Recorder:
        def __init__(self):
            self.items: list[Observation] = []

        def observe(self, observation: Observation) -> None:
            self.items.append(observation)

    recorder = Recorder()
    raw = feature_bundle()
    result = await PolicyRunner(
        ConnectorRegistry({"http": CountingConnector(feature_response())}), metrics=recorder
    ).evaluate(PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots())
    counts = [item for item in recorder.items if item.name == MetricName.NODE_QUALITY]
    durations = [item for item in recorder.items if item.name == MetricName.NODE_SECONDS]
    assert len(counts) == len(durations) == len(result.trace)
    assert all(
        isinstance(item.labels, NodeLabels) and item.labels.quality == "OK" and item.value == 1
        for item in counts
    )
    assert sorted(item.value for item in durations) == sorted(
        item["elapsed_ms"] / 1000 for item in result.trace
    )
    assert all(set(vars(item.labels)) == {"node_kind", "quality"} for item in counts)


@pytest.mark.asyncio
async def test_explicit_null_default_keeps_derived_degraded_lineage():
    """显式表达式可产生默认值，但不能把缺失来源改写为全链路完整。"""
    raw = feature_bundle()
    raw["operations"]["lookup"]["features"]["count"]["missing"] = "allow_null"
    feature = raw["graph"]["nodes"][1]["config"]
    feature["input_schema"]["properties"]["count"]["type"] = ["integer", "null"]
    feature["expressions"]["amount"] = "count == null ? 0 : count * 2"
    result = await PolicyRunner(
        ConnectorRegistry({"http": CountingConnector(feature_response(value=None))})
    ).evaluate(PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots())
    source = result.trace[0]["field_evidence"]["count"]
    derived = result.trace[1]["field_evidence"]["amount"]
    assert result.result == {"decision": "PASS"}
    assert source["status"] == "MISSING" and source["consumable"]
    assert derived["status"] == "OK" and derived["degraded"]
    assert derived["source_refs"] == [source["definition_ref"]]
    assert derived["available_at"] == source["available_at"]
    assert derived["source_watermark"] == source["source_watermark"]


@pytest.mark.asyncio
async def test_point_value_cannot_be_relabelled_as_rolling_aggregate():
    """没有来源统计边界的点值不能仅靠派生声明获得滚动窗口身份。"""
    raw = feature_bundle()
    raw["graph"]["nodes"][1]["config"]["features"]["amount"]["window"] = {
        "kind": "rolling",
        "duration_seconds": 3600,
        "end_offset_seconds": 30,
    }
    with pytest.raises(EvaluationError) as failed:
        await PolicyRunner(
            ConnectorRegistry({"http": CountingConnector(feature_response())})
        ).evaluate(
            PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots()
        )
    assert failed.value.code == "FEATURE_WINDOW_INCOMPATIBLE"
    evidence = failed.value.trace[1]["field_evidence"]["amount"]
    assert evidence["window_start"] is None and evidence["window_end"] is None
    assert evidence["expected_window_end"] == "2026-10-22T23:59:30Z"
    assert not evidence["consumable"]


@pytest.mark.asyncio
async def test_explicit_constant_time_kind_and_legacy_evidence_stays_unknown():
    """常量种类来自固定声明；旧已保存 v2 证据不回填、不修改摘要或快照。"""
    raw = feature_bundle()
    constant = raw["graph"]["nodes"][1]
    constant["bindings"] = {}
    constant["config"]["input_schema"] = {}
    constant["config"]["expressions"] = {"amount": "1200"}
    constant["config"]["features"]["amount"].update(
        temporal={"kind": "constant"}, freshness={"kind": "not_applicable"}
    )
    raw["graph"]["nodes"] = raw["graph"]["nodes"][1:]
    result = await PolicyRunner().evaluate(
        PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots()
    )
    evidence = result.trace[0]["field_evidence"]["amount"]
    assert evidence["temporal_kind"] == "constant"
    assert evidence["event_time"] is None and evidence["source_watermark"] is None
    assert evidence["computed_at"] == evidence["captured_at"]

    source = CountingConnector(feature_response())
    store = MemorySnapshots()
    plan = PolicyCompiler().compile_snapshot(feature_bundle())
    runner = PolicyRunner(ConnectorRegistry({"http": source}))
    await runner.evaluate(plan, {}, execution_context(), store)
    envelope = next(iter(store.values.values()))
    assert envelope["field_evidence"]["count"].pop("temporal_kind") == "source"
    previous = deepcopy(store.values)
    with pytest.raises(EvaluationError) as missing_kind:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
            plan, {}, execution_context(), store
        )
    assert missing_kind.value.code == "FEATURE_EVIDENCE_MISMATCH"
    assert store.values == previous and source.calls == 1
    envelope["field_evidence"]["count"]["temporal_kind"] = "constant"
    with pytest.raises(EvaluationError) as mismatched:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
            plan, {}, execution_context(), store
        )
    assert mismatched.value.code == "FEATURE_EVIDENCE_MISMATCH"
