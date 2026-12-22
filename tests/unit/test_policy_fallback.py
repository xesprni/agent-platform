"""兜底配置、真实 Runner 错误阶段和纯终态选择的边界验证。"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from test_policy_execution import (
    CountingConnector,
    MemorySnapshots,
    data_bundle,
    execution_context,
)

from agent_platform.adapters.connectors import ConnectorRegistry
from agent_platform.adapters.engines.zen import EmbeddedZenExecutor
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.fallback_validation import validate_fallback_configuration
from agent_platform.modules.policies.schemas import PolicyBundle, PolicyFallback
from agent_platform.modules.runs.fallback import FallbackDecision, RunFallback
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.runs.results import ResultSource, project_run_result
from agent_platform.orchestration.policy_runner import PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import FailureOrigin, failure_origin
from agent_platform.shared.json import digest


def policy() -> dict:
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [{"id": "result", "kind": "output", "bindings": {"score": "request.score"}}]
        },
        "output_schema": {
            "type": "object",
            "required": ["score"],
            "properties": {"score": {"type": "integer"}},
        },
        "fallback": {"result": {"score": -1}},
    }


def decision() -> FallbackDecision:
    raw = policy()
    return FallbackDecision(
        kind="RULE",
        status=RunStatus.FAILED,
        origin=FailureOrigin.EXECUTION,
        bundle=raw,
        bundle_digest=digest(raw),
        maximum_bytes=1024,
    )


def test_configuration_preserves_absence_and_requires_output_schema():
    raw = policy()
    del raw["fallback"]
    original = PolicyBundle.model_validate(raw).model_dump(mode="json")
    assert "fallback" not in original
    assert (
        PolicyBundle.model_validate({**raw, "fallback": None}).model_dump(mode="json") == original
    )
    bad = policy()
    bad["fallback"]["result"] = {"score": "wrong"}
    with pytest.raises(ValidationError):
        PolicyBundle.model_validate(bad)
    bad["graph"] = {"nodes": []}
    with pytest.raises(DomainError) as rejected:
        validate_fallback_configuration(bad)
    assert rejected.value.code == "INVALID_FALLBACK"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "\ud800"])
def test_invalid_raw_json_is_rejected_before_serialization(value):
    with pytest.raises(ValidationError):
        PolicyFallback.model_validate({"result": {"score": value}})


def test_empty_result_is_present_and_snapshots_are_not_mutated():
    effective = project_run_result(None, {})
    assert effective.effective_result == {} and effective.result_source == ResultSource.FALLBACK
    assert project_run_result({}, None).result_source == ResultSource.EXECUTION
    assert project_run_result(None, None).result_source == ResultSource.NONE
    chosen = RunFallback.select(decision())
    assert chosen == {"score": -1}


@pytest.mark.parametrize(
    "origin",
    [
        FailureOrigin.UNKNOWN,
        FailureOrigin.INPUT,
        FailureOrigin.AUTHORIZATION,
        FailureOrigin.INTEGRITY,
    ],
)
def test_rejected_failures_never_produce_fallback(origin):
    assert RunFallback.select(replace(decision(), origin=origin)) is None


@pytest.mark.parametrize(
    "status", [RunStatus.RUNNING, RunStatus.RETRY_WAIT, RunStatus.SUCCEEDED, RunStatus.CANCELLED]
)
def test_non_error_status_never_produces_fallback(status):
    assert RunFallback.select(replace(decision(), status=status)) is None


def test_invalid_bundle_budget_and_non_policy_runs_do_not_block_terminal():
    original = decision()
    assert RunFallback.select(replace(original, kind="AGENT")) is None
    assert RunFallback.select(replace(original, bundle_digest="wrong")) is None
    assert RunFallback.select(replace(original, maximum_bytes=1)) is None
    raw = policy()
    raw["fallback"]["result"] = {"score": "bad"}
    assert RunFallback.select(replace(original, bundle=raw, bundle_digest=digest(raw))) is None


async def test_same_type_error_distinguishes_input_and_output_phase():
    raw = policy()
    raw["input_schema"] = {"type": "object", "properties": {"score": {"type": "integer"}}}
    with pytest.raises(DomainError) as invalid_input:
        await PolicyRunner().evaluate(
            PolicyCompiler().compile_snapshot(raw),
            {"score": "x"},
            execution_context(),
            MemorySnapshots(),
        )
    del raw["input_schema"]
    with pytest.raises(DomainError) as invalid_output:
        await PolicyRunner().evaluate(
            PolicyCompiler().compile_snapshot(raw),
            {"score": "x"},
            execution_context(),
            MemorySnapshots(),
        )
    assert invalid_input.value.code == invalid_output.value.code == "TYPE_MISMATCH"
    assert failure_origin(invalid_input.value) == FailureOrigin.INPUT
    assert failure_origin(invalid_output.value) == FailureOrigin.EXECUTION


async def test_missing_request_binding_is_input_rejection():
    with pytest.raises(DomainError) as rejected:
        await PolicyRunner().evaluate(
            PolicyCompiler().compile_snapshot(policy()), {}, execution_context(), MemorySnapshots()
        )
    assert failure_origin(rejected.value) == FailureOrigin.INPUT


@pytest.mark.parametrize("mode", ["missing", "malformed", "write_failure"])
async def test_snapshot_failures_are_integrity_rejections(mode):
    class Snapshots(MemorySnapshots):
        async def get(self, key):
            return {"value": {}} if mode == "malformed" else await super().get(key)

    snapshots = Snapshots()
    snapshots.fail_write = mode == "write_failure"
    runner = PolicyRunner(
        ConnectorRegistry({"doris": CountingConnector()}),
        options=RunnerOptions(replay=mode == "missing"),
    )
    with pytest.raises(DomainError) as rejected:
        await runner.evaluate(
            PolicyCompiler().compile_snapshot(data_bundle()),
            {"subject": "a"},
            execution_context(),
            snapshots,
        )
    assert failure_origin(rejected.value) == FailureOrigin.INTEGRITY


@pytest.mark.parametrize("code,status", [("FORBIDDEN", 403), ("CONNECTION_DISABLED", 409)])
async def test_node_authorization_rejection_is_not_execution_failure(code, status):
    class RejectedSource:
        async def fetch(self, request, context):
            raise DomainError(code, "合成授权拒绝", status)

    with pytest.raises(DomainError) as rejected:
        await PolicyRunner(ConnectorRegistry({"doris": RejectedSource()})).evaluate(
            PolicyCompiler().compile_snapshot(data_bundle()),
            {"subject": "a"},
            execution_context(),
            MemorySnapshots(),
        )
    assert failure_origin(rejected.value) == FailureOrigin.AUTHORIZATION


async def test_unknown_sdk_exception_inside_node_has_execution_origin():
    class BrokenSource:
        async def fetch(self, request, context):
            raise RuntimeError("不能泄漏的底层正文")

    with pytest.raises(DomainError) as rejected:
        await PolicyRunner(ConnectorRegistry({"doris": BrokenSource()})).evaluate(
            PolicyCompiler().compile_snapshot(data_bundle()),
            {"subject": "a"},
            execution_context(),
            MemorySnapshots(),
        )
    assert failure_origin(rejected.value) == FailureOrigin.EXECUTION
    assert rejected.value.code == "EXECUTION_ERROR"
    assert "底层正文" not in rejected.value.message


@pytest.mark.parametrize("scope", ["node", "operation"])
async def test_request_bound_schema_failure_is_input_even_without_top_schema(scope):
    raw = data_bundle()
    schema = {"type": "object", "properties": {"subject": {"type": "integer"}}}
    if scope == "node":
        raw["graph"]["nodes"][0]["config"]["input_schema"] = schema
        raw["graph"]["nodes"][1]["config"]["input_schema"] = schema
    else:
        raw["operations"]["activity"]["input_schema"] = schema
    source = CountingConnector()
    with pytest.raises(DomainError) as rejected:
        await PolicyRunner(ConnectorRegistry({"doris": source})).evaluate(
            PolicyCompiler().compile_snapshot(raw),
            {"subject": "bad"},
            execution_context(),
            MemorySnapshots(),
        )
    assert rejected.value.code == "TYPE_MISMATCH"
    assert failure_origin(rejected.value) == FailureOrigin.INPUT and source.calls == 0


def test_fixed_connection_revision_conflict_is_integrity_rejection():
    from agent_platform.shared.execution_errors import ExecutionErrorBoundary

    assert (
        ExecutionErrorBoundary.in_node(
            DomainError("CONNECTION_REVISION_CONFLICT", "固定修订冲突", 409)
        )
        == FailureOrigin.INTEGRITY
    )


@pytest.mark.parametrize(
    "code,status,origin",
    [
        ("FORBIDDEN", 403, FailureOrigin.AUTHORIZATION),
        ("CONNECTION_DISABLED", 409, FailureOrigin.AUTHORIZATION),
        ("CONNECTION_REVISION_CONFLICT", 409, FailureOrigin.INTEGRITY),
    ],
)
async def test_parallel_rejection_is_not_hidden_by_slow_branch_timeout(code, status, origin):
    """并行分支已拒绝授权或证据时，另一分支超时不能变成可消费兜底。"""

    class RejectedSource:
        async def fetch(self, request, context):
            raise DomainError(code, "合成受保护拒绝", status)

    class SlowBranch(EmbeddedZenExecutor):
        async def expressions(self, expressions, inputs):
            if "slow" in expressions:
                await asyncio.sleep(5)
            return await super().expressions(expressions, inputs)

    raw = data_bundle()
    raw["graph"]["nodes"].append(
        {"id": "slow", "kind": "aggregate", "config": {"expressions": {"slow": "1"}}}
    )
    raw["graph"]["nodes"][-2]["bindings"]["slow"] = "nodes.slow.slow"
    plan = PolicyCompiler().compile_snapshot(raw)
    context = replace(execution_context(), deadline=datetime.now(UTC) + timedelta(seconds=0.1))
    runner = PolicyRunner(ConnectorRegistry({"doris": RejectedSource()}), expressions=SlowBranch())
    with pytest.raises(DomainError) as rejected:
        await runner.evaluate(plan, {"subject": "a"}, context, MemorySnapshots())
    assert rejected.value.code == "DEADLINE_EXCEEDED"
    assert failure_origin(rejected.value) == origin
    assert (
        RunFallback.select(
            replace(decision(), status=RunStatus.TIMED_OUT, origin=failure_origin(rejected.value))
        )
        is None
    )


def test_dynamic_order_field_is_checked_at_save_and_against_real_identity():
    raw = policy()
    raw["fallback"]["business_id_field"] = "withdraw_order_id"
    schema = raw["output_schema"]
    schema.update(additionalProperties=False)
    schema["properties"]["withdraw_order_id"] = {"type": "string", "pattern": "^WD-[0-9]+$"}
    schema["required"].append("withdraw_order_id")
    validate_fallback_configuration(raw)
    original = replace(decision(), bundle=raw, bundle_digest=digest(raw))
    for order in ("WD-001", "WD-002"):
        assert RunFallback.select(replace(original, business_id=order)) == {"score": -1, "withdraw_order_id": order}
    for missing in (None, "", "invalid"):
        assert RunFallback.select(replace(original, business_id=missing)) is None
    assert "withdraw_order_id" not in raw["fallback"]["result"]
    raw["fallback"]["result"]["withdraw_order_id"] = "WD-000"
    with pytest.raises(DomainError):
        validate_fallback_configuration(raw)
    del raw["fallback"]["result"]["withdraw_order_id"]
    schema["properties"]["withdraw_order_id"] = {"type":"integer"}
    with pytest.raises(DomainError):
        validate_fallback_configuration(raw)
