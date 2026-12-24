"""真实 ZEN 与编译/调度契约验证，不使用自制规则替身证明规则能力。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_platform.adapters.connectors import ConnectorRegistry, ConnectorResult, FetchRequest
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError, ExecutionContext


def execution_context() -> ExecutionContext:
    return ExecutionContext(
        tenant_id="tenant-a",
        actor_id="actor-a",
        run_id="run-a",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime(2026, 10, 23, tzinfo=UTC),
        attempt_token="attempt-a",
    )


def sample_bundle() -> dict:
    return json.loads(Path("tests/fixtures/policy_bundle.json").read_text())


class MemorySnapshots:
    """只验证 Runner 先保存后消费；生产 fencing 必须另以真库验证。"""

    def __init__(self) -> None:
        self.values: dict = {}
        self.fail_write = False

    async def get(self, key: str) -> dict | None:
        return self.values.get(key)

    async def put(self, key: str, value: dict) -> None:
        if self.fail_write:
            raise DomainError("FENCED", "租约已失效")
        self.values.setdefault(key, value)


class CountingConnector:
    def __init__(self, value: dict | None = None) -> None:
        self.calls = 0
        self.value = (
            value if value is not None else {"count": 7, "event": "2026-10-23T00:00:00+00:00", "available": "2026-10-23T00:00:00+00:00", "watermark": "2026-10-23T00:00:00+00:00"}
        )
        self.running = 0
        self.peak = 0

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        self.calls += 1
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(0.01)
            return ConnectorResult(value=self.value)
        finally:
            self.running -= 1


def data_bundle() -> dict:
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "data_a",
                    "kind": "data",
                    "config": {"operation_ref": "activity"},
                    "bindings": {"subject": "request.subject"},
                },
                {
                    "id": "data_b",
                    "kind": "data",
                    "config": {"operation_ref": "activity"},
                    "bindings": {"subject": "request.subject"},
                },
                {
                    "id": "feature",
                    "kind": "aggregate",
                    "config": {"expressions": {"total": "a + b"}, "input_schema": {"type": "object", "properties": {"a": {"type": "integer", "x-feature-unit": "count"}, "b": {"type": "integer", "x-feature-unit": "count"}}}},
                    "bindings": {"a": "nodes.data_a.count", "b": "nodes.data_b.count"},
                },
                {
                    "id": "aggregate",
                    "kind": "aggregate",
                    "config": {"expressions": {"decision": 'total > 10 ? "REVIEW" : "PASS"'}},
                    "bindings": {"total": "nodes.feature.total"},
                },
                {
                    "id": "result",
                    "kind": "output",
                    "bindings": {"decision": "nodes.aggregate.decision"},
                },
            ]
        },
        "operations": {
            "activity": {
                "connection_ref": "warehouse",
                "query": "SELECT :subject AS subject",
                "outputs": {"count": "count"},
                "features": {"count": {
                    "value_schema": {"type": "integer"}, "unit": "count",
                    "window": {"kind": "none"}, "missing": "fail",
                    "freshness": {"kind": "bounded", "max_age_seconds": 60},
                    "temporal": {"kind": "source", "event_time_path": "event",
                                 "available_at_path": "available", "watermark_path": "watermark"},
                }},
                "quality": {"required": True},
            }
        },
        "connections": {
            "warehouse": {
                "id": "warehouse",
                "revision": 1,
                "kind": "doris",
                "config": {"host": "warehouse.test", "database": "review"},
            }
        },
    }


@pytest.mark.asyncio
async def test_real_zen_and_fixed_bundle() -> None:
    bundle = PolicyBundle.model_validate(sample_bundle())
    plan = PolicyCompiler().compile(bundle)
    bundle.rules.clear()
    runner = PolicyRunner()
    high = await runner.evaluate(plan, {"amount": 120}, execution_context(), MemorySnapshots())
    low = await runner.evaluate(plan, {"amount": 20}, execution_context(), MemorySnapshots())
    assert high.result == {"decision": "REVIEW"}
    assert low.result == {"decision": "PASS"}
    assert high.trace[0]["engine_trace"]["expr"]["traceData"]["decision"]["result"] == "REVIEW"
    assert high.bundle_digest == low.bundle_digest


@pytest.mark.asyncio
async def test_shared_fetch_persisted_before_consumption_and_replay() -> None:
    connector = CountingConnector()
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(data_bundle()))
    runner = PolicyRunner(ConnectorRegistry({"doris": connector}))
    snapshots = MemorySnapshots()
    context = execution_context()
    outcome = await runner.evaluate(plan, {"subject": "123"}, context, snapshots)
    assert outcome.result == {"decision": "REVIEW"}
    assert connector.calls == 1
    assert len(snapshots.values) == 1
    assert outcome.trace[0]["evidence_key"] == outcome.trace[1]["evidence_key"]
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
        plan, {"subject": "123"}, context, snapshots
    )
    assert replay.result == outcome.result
    assert [row["node_id"] for row in replay.trace] == [
        "data_a",
        "data_b",
        "feature",
        "aggregate",
        "result",
    ]


@pytest.mark.asyncio
async def test_replay_missing_snapshot_never_fetches() -> None:
    connector = CountingConnector()
    runner = PolicyRunner(
        ConnectorRegistry({"doris": connector}), options=RunnerOptions(replay=True)
    )
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(data_bundle()))
    with pytest.raises(EvaluationError, match="必需节点") as caught:
        await runner.evaluate(plan, {"subject": "123"}, execution_context(), MemorySnapshots())
    assert caught.value.code == "SNAPSHOT_MISSING"
    assert connector.calls == 0


@pytest.mark.asyncio
async def test_snapshot_fencing_prevents_downstream_consumption() -> None:
    snapshots = MemorySnapshots()
    snapshots.fail_write = True
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(data_bundle()))
    with pytest.raises(EvaluationError) as caught:
        await PolicyRunner(ConnectorRegistry({"doris": CountingConnector()})).evaluate(
            plan, {"subject": "123"}, execution_context(), snapshots
        )
    assert caught.value.code == "FENCED"
    assert all(row["status"] == "ERROR" for row in caught.value.trace)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"event": "2026-10-23T00:00:00+00:00", "available": "2026-10-23T00:00:00+00:00", "watermark": "2026-10-23T00:00:00+00:00"}, "MISSING"),
        ({"count": 7, "event": "2026-10-23T00:00:00+00:00", "available": "2026-10-23T00:00:00+00:00", "watermark": "2025-01-01T00:00:00+00:00"}, "STALE"),
        ({"count": 7, "event": "2026-10-23T00:00:00+00:00", "available": "2026-10-23T00:00:00+00:00"}, "STALE"),
    ],
)
async def test_quality_is_not_false_negative(value: dict, expected: str) -> None:
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(data_bundle()))
    with pytest.raises(EvaluationError) as caught:
        await PolicyRunner(ConnectorRegistry({"doris": CountingConnector(value)})).evaluate(
            plan, {"subject": "123"}, execution_context(), MemorySnapshots()
        )
    assert caught.value.trace[0]["status"] == expected
    assert caught.value.trace[-1]["status"] == "ERROR"


@pytest.mark.parametrize(
    "mutation,code",
    [
        (
            lambda b: b["graph"]["edges"].append({"source": "result", "target": "review"}),
            "CYCLIC_GRAPH",
        ),
        (
            lambda b: b["graph"]["nodes"][0]["bindings"].update({"x": "nodes.unknown.x"}),
            "INVALID_BINDING",
        ),
        (
            lambda b: b["rules"]["review.json"]["nodes"][1].update({"type": "functionNode"}),
            "UNSAFE_RULE_NODE",
        ),
        (
            lambda b: b.update({"input_schema": {"$ref": "https://example.test/schema"}}),
            "EXTERNAL_SCHEMA_REF",
        ),
    ],
)
def test_compiler_rejects_unsafe_or_invalid_graph(mutation, code: str) -> None:
    bundle = sample_bundle()
    mutation(bundle)
    with pytest.raises(DomainError) as caught:
        PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    assert caught.value.code == code


async def test_bounded_concurrency_and_different_parameter_isolation() -> None:
    bundle = data_bundle()
    bundle["graph"]["nodes"][1]["bindings"] = {"subject": "request.other"}
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    connector = CountingConnector()
    runner = PolicyRunner(
        ConnectorRegistry({"doris": connector}), options=RunnerOptions(max_concurrency=1)
    )
    await runner.evaluate(
        plan, {"subject": "a", "other": "b"}, execution_context(), MemorySnapshots()
    )
    assert connector.calls == 2
    assert connector.peak == 1


async def test_input_types_and_deadline() -> None:
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(sample_bundle()))
    with pytest.raises(DomainError) as caught:
        await PolicyRunner().evaluate(
            plan, {"amount": "bad"}, execution_context(), MemorySnapshots()
        )
    assert caught.value.code == "TYPE_MISMATCH"
    from dataclasses import replace

    with pytest.raises(DomainError) as caught:
        await PolicyRunner().evaluate(
            plan,
            {"amount": 1},
            replace(execution_context(), deadline=datetime.now(UTC) - timedelta(seconds=1)),
            MemorySnapshots(),
        )
    assert caught.value.code == "DEADLINE_EXCEEDED"


def test_static_binding_type_mismatch() -> None:
    bundle = sample_bundle()
    bundle["graph"]["nodes"][0]["config"]["input_schema"] = {
        "type": "object",
        "properties": {"amount": {"type": "string"}},
        "required": ["amount"],
    }
    with pytest.raises(DomainError) as caught:
        PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    assert caught.value.code == "BINDING_TYPE_MISMATCH"


async def test_skipped_optional_branch_is_explicit() -> None:
    bundle = data_bundle()
    bundle["graph"]["nodes"][0]["config"]["when"] = "false"
    bundle["graph"]["nodes"][1]["config"]["when"] = "false"
    feature = bundle["graph"]["nodes"][2]
    feature["config"]["quality"] = {"required": False}
    feature["config"]["expressions"] = {"total": "a == null ? 0 : a + b"}
    connector = CountingConnector()
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    with pytest.raises(EvaluationError) as rejected:
        await PolicyRunner(ConnectorRegistry({"doris": connector})).evaluate(
            plan, {"subject": "123"}, execution_context(), MemorySnapshots()
        )
    assert rejected.value.code == "UPSTREAM_UNAVAILABLE"
    assert rejected.value.trace[0]["status"] == "SKIPPED"
    assert connector.calls == 0


class FailingConnector:
    """按参数注入明确根因，保留真实 DAG 与 ZEN 执行。"""

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = errors

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        code = self.errors.get(str(request.parameters["subject"]))
        if code:
            raise DomainError(code, "测试来源失败")
        return ConnectorResult(value={"count": 7, "watermark": "2026-10-23T00:00:00+00:00"})


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        ({"a": "SOURCE_UNAVAILABLE", "b": "QUERY_TIMEOUT"}, "SOURCE_UNAVAILABLE"),
        ({"a": "SOURCE_UNAVAILABLE", "b": "HTTP_SOURCE_REJECTED"}, "HTTP_SOURCE_REJECTED"),
        ({"a": "HTTP_SOURCE_REJECTED", "b": "SOURCE_UNAVAILABLE"}, "HTTP_SOURCE_REJECTED"),
    ],
)
async def test_root_failure_order_and_permanent_precedence(reverse, errors, expected) -> None:
    """任意声明顺序保留全图证据，传播错误不能遮蔽根因或误重试永久失败。"""
    bundle = data_bundle()
    bundle["graph"]["nodes"][1]["bindings"] = {"subject": "request.other"}
    if reverse:
        bundle["graph"]["nodes"].reverse()
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    with pytest.raises(EvaluationError) as caught:
        await PolicyRunner(ConnectorRegistry({"doris": FailingConnector(errors)})).evaluate(
            plan, {"subject": "a", "other": "b"}, execution_context(), MemorySnapshots()
        )
    assert caught.value.code == expected
    assert len(caught.value.trace) == 5
    assert {row["node_id"]: row["error_code"] for row in caught.value.trace} == {
        "data_a": errors["a"],
        "data_b": errors["b"],
        "feature": "UPSTREAM_UNAVAILABLE",
        "aggregate": "UPSTREAM_UNAVAILABLE",
        "result": "UPSTREAM_UNAVAILABLE",
    }


@pytest.mark.parametrize("consume", [False, True])
async def test_optional_source_only_blocks_required_consumers(consume: bool) -> None:
    """当前严格绑定不会把不可用来源补null；可选节点也不能制造下游成功。"""
    bundle = data_bundle()
    bundle["operations"]["activity"]["quality"]["required"] = False
    if not consume:
        feature = bundle["graph"]["nodes"][2]
        feature["config"]["quality"] = {"required": False}
        feature["config"]["expressions"] = {"total": "a == null ? 0 : a + b"}
    bundle["graph"]["nodes"].reverse()
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    runner = PolicyRunner(ConnectorRegistry({"doris": FailingConnector({"a": "QUERY_TIMEOUT"})}))
    if consume:
        with pytest.raises(EvaluationError) as caught:
            await runner.evaluate(plan, {"subject": "a"}, execution_context(), MemorySnapshots())
        assert caught.value.code == "QUERY_TIMEOUT"
    else:
        with pytest.raises(EvaluationError) as rejected:
            await runner.evaluate(plan, {"subject": "a"}, execution_context(), MemorySnapshots())
        assert rejected.value.code == "QUERY_TIMEOUT"
        assert rejected.value.trace[0]["error_code"] == "QUERY_TIMEOUT"


@pytest.mark.parametrize("required", [False, True])
async def test_scheduling_edge_does_not_invent_consumed_failure(required: bool) -> None:
    """纯依赖边只控制就绪顺序；未消费的可选失败不影响其他分支的根因。"""
    from copy import deepcopy

    bundle = data_bundle()
    bundle["operations"]["secondary"] = deepcopy(bundle["operations"]["activity"])
    bundle["operations"]["secondary"]["quality"]["required"] = required
    bundle["graph"]["nodes"][1]["config"]["operation_ref"] = "secondary"
    bundle["graph"]["nodes"][1]["bindings"] = {"subject": "request.other"}
    bundle["graph"]["nodes"][2]["bindings"] = {"a": "nodes.data_a.count"}
    bundle["graph"]["nodes"][2]["config"]["expressions"] = {"total": "a"}
    bundle["graph"]["edges"] = [{"source": "data_b", "target": "result"}]
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    runner = PolicyRunner(
        ConnectorRegistry(
            {
                "doris": FailingConnector(
                    {
                        "a": "QUERY_TIMEOUT",
                        "b": "HTTP_SOURCE_REJECTED",
                    }
                )
            }
        )
    )
    with pytest.raises(EvaluationError) as caught:
        await runner.evaluate(
            plan, {"subject": "a", "other": "b"}, execution_context(), MemorySnapshots()
        )
    assert caught.value.code == ("HTTP_SOURCE_REJECTED" if required else "QUERY_TIMEOUT")


async def test_rule_executor_protocol_does_not_require_expression_methods() -> None:
    """替代规则服务只实现求值，特征/条件仍可组合默认真实 ZEN。"""
    from agent_platform.adapters.engines.base import RuleResult

    class AlternativeRules:
        def __init__(self) -> None:
            self.references: list[str] = []

        async def evaluate(self, plan, rule_ref, inputs, context) -> RuleResult:
            self.references.append(rule_ref)
            assert rule_ref in plan.bundle.rules
            return RuleResult(value={"decision": "PASS"}, trace={"backend": "test"})

    rules = AlternativeRules()
    bundle = sample_bundle()
    bundle["graph"]["nodes"][0]["config"]["when"] = "true"
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle))
    outcome = await PolicyRunner(executor=rules).evaluate(
        plan, {"amount": 120}, execution_context(), MemorySnapshots()
    )
    assert outcome.result == {"decision": "PASS"}
    assert rules.references == ["review.json"]
    assert outcome.trace[0]["engine_trace"] == {"backend": "test"}


def test_original_snapshot_identity_and_normalized_cache_are_independent():
    """兼容默认值可复用引擎，但不能串用原始身份，输入/读取后修改也不能污染计划。"""
    from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
    from agent_platform.modules.policies.compiler import content_digest

    legacy = sample_bundle()
    legacy["connections"] = {"source": {"id": "source", "revision": 1, "kind": "http", "config": {"base_url": "http://fixture.test"}}}
    normalized = PolicyBundle.model_validate(legacy).model_dump(mode="json")
    assert "pool_pre_ping" not in legacy["connections"]["source"]["config"]
    compiler = PolicyCompiler()
    old = compiler.compile_snapshot(legacy, content_digest(legacy))
    new = compiler.compile_snapshot(normalized, content_digest(normalized))
    assert old.bundle_digest != new.bundle_digest
    assert old.execution_digest == new.execution_digest
    assert old.snapshot == legacy and new.snapshot == normalized
    engine = EmbeddedZenExecutor()
    assert engine._engine(old) is engine._engine(new)
    legacy["connections"]["source"]["config"]["base_url"] = "http://changed.test"
    copied = old.snapshot
    copied["graph"] = {}
    assert old.bundle.connections["source"].config.base_url == "http://fixture.test"
    assert old.snapshot["graph"] != {}
    assert old.bundle_digest != content_digest(legacy)
    with pytest.raises(DomainError) as mismatch:
        compiler.compile_snapshot(legacy, old.bundle_digest)
    assert mismatch.value.code == "BUNDLE_DIGEST_MISMATCH"
    invalid = new.snapshot
    invalid["graph"] = {"nodes": [{"id": "context", "kind": "context"}], "edges": []}
    with pytest.raises(DomainError) as invalid_graph:
        compiler.compile_snapshot(invalid)
    assert invalid_graph.value.code == "OUTPUT_COUNT"


@pytest.mark.asyncio
async def test_shared_execution_cache_does_not_change_outcome_identity():
    from agent_platform.modules.policies.compiler import content_digest

    raw = sample_bundle()
    normalized = PolicyBundle.model_validate(raw).model_dump(mode="json")
    old = PolicyCompiler().compile_snapshot(raw)
    new = PolicyCompiler().compile_snapshot(normalized)
    assert old.execution_digest == new.execution_digest
    runner = PolicyRunner()
    for plan, expected in [(old, raw), (new, normalized), (old, raw)]:
        result = await runner.evaluate(
            plan, {"amount": 100}, execution_context(), MemorySnapshots()
        )
        assert result.bundle_digest == content_digest(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("inherit", [True, False])
async def test_ruleset_inherit_or_map_preceding_output(inherit: bool) -> None:
    raw = sample_bundle()
    rule = raw["graph"]["nodes"][0]
    raw["graph"]["nodes"].insert(0, {
        "id": "previous", "kind": "context",
        "bindings": {"amount": "request.amount", "limit": "request.limit", "extra": "request.extra"},
    })
    if inherit:
        rule["config"]["inherit_input_from"] = "previous"
        # 遗留自定义映射不会成为调度依赖或输入来源。
        rule["bindings"] = {"amount": "nodes.missing.amount"}
        rule["config"]["input_schema"] = {
            "required": ["amount", "limit", "extra"],
            "properties": {"extra": {"const": {"active": True}}},
        }
    else:
        raw["graph"]["nodes"].extend([
            {"id": "profile", "kind": "context", "bindings": {"metadata": "request.extra"}},
            {"id": "payment", "kind": "context", "bindings": {"total": "request.amount"}},
        ])
        rule["bindings"] = {
            "amount": "nodes.previous.limit",
            "active": "nodes.profile.metadata.active",
            "payment": "nodes.payment",
        }
        rule["config"]["input_schema"] = {
            "required": ["amount", "active", "payment"],
            "properties": {
                "amount": {"type": "integer"},
                "active": {"const": True},
                "payment": {"const": {"total": 120}},
            },
            "additionalProperties": False,
        }
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(raw))
    expected_sources = {"previous"} if inherit else {"previous", "profile", "payment"}
    assert set(dict(plan.dependencies)["review"]) == expected_sources
    outcome = await PolicyRunner().evaluate(
        plan, {"amount": 120, "limit": 20, "extra": {"active": True}},
        execution_context(), MemorySnapshots(),
    )
    assert outcome.result == {"decision": "REVIEW" if inherit else "PASS"}
