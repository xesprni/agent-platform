"""Workflow 图契约与回放验证；外部执行端替身只用于核验映射、调度与追踪。"""

from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.llm.runtime_contracts import LlmNodeResult
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.orchestration.policy_runner import EvaluationError, PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError, ExecutionContext
from agent_platform.shared.json import digest


class Snapshots:
    """内存端只证明图层先保存后消费，不替代数据库租约验证。"""

    def __init__(self):
        self.values = {}

    async def get(self, key):
        return self.values.get(key)

    async def put(self, key, value):
        self.values.setdefault(key, value)


def context():
    return ExecutionContext(
        tenant_id="test",
        actor_id="actor",
        run_id="run",
        as_of_time=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(seconds=20),
        attempt_token="token",
    )


def bundle():
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "tool",
                    "kind": "tool",
                    "config": {
                        "tool": {"name": "rules.list", "tools": {"builtin": ["rules.list"]}},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"seed": "request.seed"},
                },
                {
                    "id": "agent",
                    "kind": "agent",
                    "config": {
                        "agent": {"profile_id": "profile", "revision": 2},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"value": "nodes.tool.value"},
                },
                {"id": "output", "kind": "output", "bindings": {"result": "nodes.agent.value"}},
            ],
            "edges": [],
        },
    }


class Executor:
    """记录实际消费输入，模拟两种外部节点的返回值和固定证据。"""

    def __init__(self):
        self.calls = []

    async def evaluate(self, request, context, snapshots, *, replay):
        self.calls.append((request.node.kind, request.inputs))
        value = {"value": request.inputs.get("seed", request.inputs.get("value")) + 1}
        identity = digest({"node": request.node.model_dump(mode="json"), "inputs": request.inputs})
        key = f"workflow:{request.node.id}:{identity}:final"
        await snapshots.put(key, {"identity": identity, "value": value})
        return LlmNodeResult(value=value, evidence={}, evidence_key=key)


async def test_mapping_trace_and_offline_replay():
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle()))
    executor = Executor()
    snapshots = Snapshots()
    result = await PolicyRunner(workflow_executor=executor).evaluate(
        plan, {"seed": 3}, context(), snapshots
    )
    assert result.result == {"result": 5}
    assert executor.calls == [("tool", {"seed": 3}), ("agent", {"value": 4})]
    assert result.trace[1]["input"] == {"value": 4}
    assert result.trace[1]["output"] == {"value": 5}
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
        plan, {"seed": 3}, context(), snapshots
    )
    assert replay.result == result.result
    assert len(executor.calls) == 2
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
            plan, {"seed": 9}, context(), snapshots
        )
    assert error.value.code == "SNAPSHOT_MISSING"


@pytest.mark.parametrize(
    "kind,config,code",
    [
        (
            "tool",
            {"tool": {"name": "rules.publish", "tools": {"builtin": ["rules.publish"]}}},
            "LLM_TOOL_APPROVAL_REQUIRED",
        ),
        (
            "tool",
            {"tool": {"name": "rules.list", "tools": {"builtin": []}}},
            "WORKFLOW_TOOL_REQUIRED",
        ),
        ("agent", {"agent": {"profile_id": ""}}, "WORKFLOW_AGENT_REQUIRED"),
        ("policy", {"policy": {"policy_id": ""}}, "WORKFLOW_POLICY_REQUIRED"),
        ("aggregate", {"agent": {"profile_id": "profile"}}, "WORKFLOW_CONFIG_OWNER"),
    ],
)
def test_invalid_execution_nodes_fail_before_io(kind, config, code):
    raw = bundle()
    raw["graph"]["nodes"][0].update(
        kind=kind, config={**config, "output_schema": {"type": "object"}}
    )
    with pytest.raises(DomainError) as error:
        PolicyCompiler().compile(PolicyBundle.model_validate(raw))
    assert error.value.code == code


async def test_missing_runtime_does_not_silently_pass():
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(bundle()))
    with pytest.raises(EvaluationError) as error:
        await PolicyRunner().evaluate(plan, {"seed": 1}, context(), Snapshots())
    assert error.value.code == "WORKFLOW_UNAVAILABLE"
    assert error.value.trace[0]["status"] == "ERROR"


@pytest.mark.parametrize(
    "code",
    [
        "WORKFLOW_CONTEXT_MISMATCH",
        "WORKFLOW_EVIDENCE_MISMATCH",
        "WORKFLOW_AGENT_FAILED",
        "WORKFLOW_CALL_CYCLE",
    ],
)
def test_workflow_integrity_failures_cannot_become_business_fallback(code):
    from agent_platform.shared.execution_errors import ExecutionErrorBoundary, FailureOrigin

    assert (
        ExecutionErrorBoundary.in_node(DomainError(code, "测试拒绝", 409))
        == FailureOrigin.INTEGRITY
    )


def test_successful_simulation_reports_persisted_status():
    from types import SimpleNamespace

    from agent_platform.modules.runs.simulation import SimulationService

    run = SimpleNamespace(
        uid="run",
        status="SUCCEEDED",
        result={"value": 1},
        fallback_result=None,
        trace=[],
        bundle_digest="digest",
    )
    assert SimulationService._response(run)["status"] == "SUCCEEDED"


def test_application_workflow_read_capability_is_ephemeral() -> None:
    """外部应用只在固定 Workflow 节点内部读取资源，不改变身份权限集合。"""
    from agent_platform.modules.identity.schemas import Actor, Permission

    actor = Actor(
        id="service",
        internal_id=1,
        tenant_id="test",
        username="application:service",
        kind="service",
        permissions=frozenset({Permission.EXECUTE, Permission.DATA_READ}),
    )
    with pytest.raises(DomainError):
        actor.require(Permission.READ)
    runtime = actor.model_copy(update={"workflow_runtime_read": True})
    runtime.require(Permission.READ)
    assert Permission.READ not in runtime.permissions
    assert Permission.READ not in actor.permissions


def test_policy_workflow_child_inherits_simulation_mode() -> None:
    from agent_platform.modules.runs.schemas import RunClaim
    from agent_platform.modules.workflows.execution import WorkflowExecution

    claim = RunClaim(
        run_id="run",
        internal_id=1,
        attempt=1,
        context=context(),
        bundle={},
        inputs={},
        bundle_digest="digest",
        mode="AGENT_SIMULATION",
    )
    from dataclasses import replace

    assert WorkflowExecution._child_policy_mode(claim) == "AGENT_SIMULATION"
    assert WorkflowExecution._child_policy_mode(replace(claim, mode="ONLINE")) == "WORKFLOW"
    assert WorkflowExecution._child_agent_mode(claim) == "AGENT_SIMULATION"
    assert WorkflowExecution._child_agent_mode(replace(claim, mode="ONLINE")) == "WORKFLOW"
    snapshot = replace(claim, mode="SNAPSHOT_REPLAY")
    assert WorkflowExecution._child_policy_mode(snapshot) == "SNAPSHOT_REPLAY"
    assert WorkflowExecution._child_agent_mode(snapshot) == "SNAPSHOT_REPLAY"


def test_workflow_parent_resolution_rejects_conflicting_legacy_marker() -> None:
    from agent_platform.modules.workflows.execution import WorkflowExecution

    assert WorkflowExecution._resolve_parent("normalized", None) == "normalized"
    assert WorkflowExecution._resolve_parent(None, "legacy") == "legacy"
    with pytest.raises(DomainError) as error:
        WorkflowExecution._resolve_parent("normalized", "legacy")
    assert error.value.code == "WORKFLOW_PARENT_CONFLICT"


def test_workflow_parent_binding_accepts_simulation_mode() -> None:
    from agent_platform.modules.agents.conversations import WorkflowParentBinding
    from agent_platform.modules.runs.schemas import RunClaim

    claim = RunClaim(
        run_id="run",
        internal_id=1,
        attempt=1,
        context=context(),
        bundle={},
        inputs={},
        bundle_digest="digest",
        mode="SIMULATION",
    )
    assert WorkflowParentBinding(claim=claim, node_id="agent", mode="SIMULATION").mode == "SIMULATION"
