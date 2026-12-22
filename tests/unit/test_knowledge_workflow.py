"""知识库节点静态契约、下游映射与固定证据回放。"""

import pytest
from test_workflow_nodes import Snapshots, context

from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.schemas import PolicyBundle
from agent_platform.modules.runs.replay_coverage import replay_coverage
from agent_platform.modules.workflows.execution import WorkflowExecution
from agent_platform.orchestration.policy_runner import PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

BASE = "01b76110-d897-46c4-b0f9-e81ef58f27ff"


def bundle():
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "search",
                    "kind": "knowledge",
                    "config": {
                        "knowledge": {"base_id": BASE, "revision": 2},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"query": "request.question"},
                },
                {"id": "output", "kind": "output", "bindings": {"reply": "nodes.search"}},
            ],
        },
    }


@pytest.mark.parametrize(
    "problem,code",
    [
        ("unselected", "KNOWLEDGE_BASE_REQUIRED"),
        ("wrong-kind", "WORKFLOW_CONFIG_OWNER"),
        ("no-query", "KNOWLEDGE_QUERY_REQUIRED"),
        ("wrong-type", "BINDING_TYPE_MISMATCH"),
    ],
)
def test_knowledge_config_validation(problem, code):
    raw = bundle()
    node = raw["graph"]["nodes"][0]
    if problem == "unselected":
        node["config"]["knowledge"]["base_id"] = ""
    if problem == "wrong-kind":
        node["kind"] = "context"
    if problem == "no-query":
        node["bindings"] = {}
    if problem == "wrong-type":
        raw["input_schema"] = {"type": "object", "properties": {"question": {"type": "number"}}}
    with pytest.raises(DomainError) as failure:
        PolicyCompiler().compile(PolicyBundle.model_validate(raw))
    assert failure.value.code == code


async def test_knowledge_trace_and_frozen_answer_replay():
    raw = bundle()
    plan = PolicyCompiler().compile(PolicyBundle.model_validate(raw))
    snapshots = Snapshots()
    result = {
        "matched": True,
        "answer": "经核实的答案",
        "reason": "match",
        "citations": [
            {"knowledge_base_id": BASE, "knowledge_base_revision": 2, "article_revision": 1}
        ],
    }

    class FixedAnswer:
        async def evaluate(self, request, context, snapshots, *, replay):
            assert request.node.config.knowledge.revision == 2
            assert request.inputs == {"query": "测试问题"}
            identity = digest(
                {"node": request.node.model_dump(mode="json"), "inputs": request.inputs}
            )
            key = f"workflow:{request.node.id}:{identity}:final"
            return await WorkflowExecution._store_result(request, snapshots, identity, key, result)

    run_input = {"question": "测试问题"}
    live = await PolicyRunner(workflow_executor=FixedAnswer()).evaluate(
        plan, run_input, context(), snapshots
    )
    assert live.result == {"reply": result}
    assert live.trace[0]["input"] == {"query": "测试问题"}
    assert live.trace[0]["output"]["citations"] == result["citations"]
    assert replay_coverage(raw, live.trace).ratio == 1
    replay = await PolicyRunner(options=RunnerOptions(replay=True)).evaluate(
        plan, run_input, context(), snapshots
    )
    assert replay.result == live.result
