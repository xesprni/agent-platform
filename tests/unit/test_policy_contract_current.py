"""只支持当前策略格式，旧正文不因默认值、容错保存或重取数被冒充为新证据。"""

from copy import deepcopy

import pytest
from test_policy_execution import CountingConnector, MemorySnapshots, data_bundle, execution_context

from agent_platform.adapters.connectors import ConnectorRegistry
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.contract_maintenance import current_pure_calculation
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize("version", [None, 1, True, 2.0, "2", 3])
def test_raw_old_or_ambiguous_version_cannot_reach_compilation_or_draft_save(version):
    raw = {"schema_version": version, "graph": {"nodes": []}}
    if version is None:
        raw.pop("schema_version")
    for operation in (PolicyCompiler().compile_snapshot, RuleService._normalize_bundle):
        with pytest.raises(DomainError) as rejected:
            operation(raw)
        assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    incomplete_current = {"schema_version": 2, "graph": {"nodes": []}}
    assert RuleService._normalize_bundle(incomplete_current) == incomplete_current


@pytest.mark.parametrize("version", [None, 1])
async def test_saved_old_evidence_never_triggers_recollection(version):
    connector = CountingConnector()
    runner = PolicyRunner(ConnectorRegistry({"doris": connector}))
    plan = PolicyCompiler().compile_snapshot(data_bundle())
    snapshots = MemorySnapshots()
    await runner.evaluate(plan, {"subject": "a"}, execution_context(), snapshots)
    for envelope in snapshots.values.values():
        if version is None:
            envelope.pop("evidence_schema_version")
        else:
            envelope["evidence_schema_version"] = version
    with pytest.raises(EvaluationError) as rejected:
        await runner.evaluate(plan, {"subject": "a"}, execution_context(), snapshots)
    assert rejected.value.code == "FEATURE_EVIDENCE_VERSION_UNSUPPORTED"
    assert connector.calls == 1


def old_calculation():
    return {"schema_version": 1, "graph": {"nodes": [
        {"id": "derive", "kind": "feature", "bindings": {"amount": "request.amount"},
         "config": {"expressions": {"score": "amount * 2"}, "when": "amount >= 0",
                    "input_schema": {"type": "object"}, "output_schema": {"type": "object"}}},
        {"id": "out", "kind": "output", "bindings": {"score": "nodes.derive.score"}},
    ]}}


async def test_pure_calculation_conversion_keeps_expressions_bindings_and_type_behavior():
    before = old_calculation()
    frozen = deepcopy(before)
    converted = current_pure_calculation(before)
    assert before == frozen
    assert converted["schema_version"] == 2
    original, current = before["graph"]["nodes"][0], converted["graph"]["nodes"][0]
    assert current["kind"] == "aggregate"
    assert current["bindings"] == original["bindings"]
    for field in ("expressions", "when", "input_schema", "output_schema"):
        assert current["config"][field] == original["config"][field]
    plan = PolicyCompiler().compile_snapshot(converted)
    result = await PolicyRunner().evaluate(plan, {"amount": 3}, execution_context(), MemorySnapshots())
    assert result.result == {"score": 6}
    with pytest.raises(EvaluationError):
        await PolicyRunner().evaluate(plan, {}, execution_context(), MemorySnapshots())


@pytest.mark.parametrize("mutation", [
    lambda b: b["graph"]["nodes"][0]["config"].update(quality={"required": False}),
    lambda b: b["graph"]["nodes"][0]["config"].update(features={"score": {}}),
    lambda b: b["graph"]["nodes"][0].update(kind="data"),
    lambda b: b.update(operations={"lookup": {}}),
])
def test_unsafe_or_unknown_source_is_not_automatically_converted(mutation):
    raw = old_calculation()
    mutation(raw)
    with pytest.raises(DomainError) as rejected:
        current_pure_calculation(raw)
    assert rejected.value.code == "MAINTENANCE_CANNOT_INFER"


def test_archive_guard_refuses_mutation_even_at_exact_revision():
    row = Change(id="archived", revision=1, status=ChangeStatus.ARCHIVED)
    with pytest.raises(DomainError) as rejected:
        RuleService.assert_revision(row, 1)
    assert rejected.value.code == "CHANGE_ARCHIVED"
