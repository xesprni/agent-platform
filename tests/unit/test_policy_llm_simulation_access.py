"""无取数操作的LLM候选仍必须匹配人工发布基线。"""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from agent_platform.modules.agents.tools.simulation_access import (
    AgentSimulationAccess,
    SimulationAccessTarget,
)
from agent_platform.modules.connections.doris_schemas import DorisToolContext
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.shared.contracts import ExecutionContext, InputRejectedError


def target_bundle() -> PolicyBundle:
    return PolicyBundle.model_validate({"schema_version": 2, "graph": {"nodes": [
        {"id": "llm", "kind": "llm", "config": {"llm": {"model_ref": "model", "model_id": "test"}}},
        {"id": "result", "kind": "output", "bindings": {"text": "nodes.llm.text"}},
    ], "edges": []}})


@pytest.mark.parametrize("change", ["no_baseline", "prompt", "binding", "output", "none"])
async def test_llm_candidate_is_checked_even_without_data_operations(change: str) -> None:
    bundle = target_bundle()
    candidate = bundle.model_copy(deep=True)
    if change == "prompt":
        assert candidate.graph.nodes[0].config.llm is not None
        candidate.graph.nodes[0].config.llm.task_template = "其他任务"
    elif change == "binding":
        candidate.graph.nodes[0].bindings = {"input": "request.other"}
    elif change == "output":
        candidate.graph.nodes[0].config.output_schema = {"type": "object", "required": ["different"]}
    session = AsyncMock()
    session.scalar.return_value = None if change == "no_baseline" else SimpleNamespace(bundle=bundle.model_dump(mode="json"))
    context = DorisToolContext(execution=ExecutionContext(tenant_id="test", actor_id=str(uuid4()),
        run_id=str(uuid4()), deadline=None, as_of_time=datetime.now(UTC), attempt_token="test"),
        tool_call_id="test", bindings=())
    access = AgentSimulationAccess(MagicMock(), MagicMock())
    target = SimulationAccessTarget(policy_id=str(uuid4()), base_version=1, bundle=candidate)
    if change == "none":
        await access.validate(session, target, context)
    else:
        with pytest.raises(InputRejectedError) as failure:
            await access.validate(session, target, context)
        assert failure.value.code == "SIMULATION_LLM_NOT_APPROVED"
    session.scalar.assert_awaited_once()

@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("tool", "SIMULATION_TOOL_NOT_APPROVED"),
        ("agent", "SIMULATION_AGENT_NOT_APPROVED"),
        ("policy", "SIMULATION_POLICY_NOT_APPROVED"),
    ],
)
async def test_workflow_nodes_require_published_baseline(kind: str, code: str) -> None:
    """没有取数节点的 Workflow 也必须经过人工发布基线治理。"""
    bundle = PolicyBundle.model_validate(
        {
            "schema_version": 2,
            "graph": {
                "nodes": [
                    {
                        "id": "step",
                        "kind": kind,
                        "config": {
                            kind: {
                                "name": "rules.list",
                                "tools": {"builtin": ["rules.list"]},
                            }
                            if kind == "tool"
                            else (
                                {"profile_id": str(uuid4()), "revision": 1}
                                if kind == "agent"
                                else {"policy_id": str(uuid4()), "version": 1}
                            ),
                            "output_schema": {"type": "object"},
                        },
                    },
                    {"id": "result", "kind": "output", "bindings": {"value": "nodes.step"}},
                ],
            },
        }
    )
    session = AsyncMock()
    session.scalar.return_value = None
    context = DorisToolContext(
        execution=ExecutionContext(
            tenant_id="test",
            actor_id=str(uuid4()),
            run_id=str(uuid4()),
            deadline=None,
            as_of_time=datetime.now(UTC),
            attempt_token="test",
        ),
        tool_call_id="test",
        bindings=(),
    )
    access = AgentSimulationAccess(MagicMock(), MagicMock())
    target = SimulationAccessTarget(policy_id=str(uuid4()), base_version=1, bundle=bundle)
    with pytest.raises(InputRejectedError) as failure:
        await access.validate(session, target, context)
    assert failure.value.code == code
