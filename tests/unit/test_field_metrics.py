"""字段缺失/派生降级的观测保留，不以整个节点OK替代字段完整性。"""

from test_feature_contracts import feature_bundle, feature_response
from test_policy_execution import CountingConnector, MemorySnapshots, execution_context

from agent_platform.adapters.connectors import ConnectorRegistry
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics


async def test_nullable_and_derived_quality_is_counted_without_field_labels():
    raw = feature_bundle()
    raw["operations"]["lookup"]["features"]["count"]["missing"] = "allow_null"
    feature = raw["graph"]["nodes"][1]["config"]
    feature["input_schema"]["properties"]["count"]["type"] = ["integer", "null"]
    feature["expressions"]["amount"] = "count == null ? 0 : count * 2"
    metrics = ProcessMetrics(role=ProcessRole.EMBEDDED, instrumented=frozenset(MetricName))
    result = await PolicyRunner(
        ConnectorRegistry({"http": CountingConnector(feature_response(value=None))}),
        metrics=metrics,
    ).evaluate(PolicyCompiler().compile_snapshot(raw), {}, execution_context(), MemorySnapshots())
    assert result.result == {"decision": "PASS"}
    fields = [s for s in metrics.snapshot().series if s.name == MetricName.FIELD_QUALITY]
    assert {(s.labels, s.total) for s in fields} == {
        (("data", "MISSING", "degraded"), 1),
        (("feature", "OK", "degraded"), 1),
    }
    assert all(
        s.labels[-1] == "OK" for s in metrics.snapshot().series if s.name == MetricName.NODE_QUALITY
    )
    assert metrics.snapshot().diagnostics.rejected == 0
