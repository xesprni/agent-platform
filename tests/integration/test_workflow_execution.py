"""真实 MySQL、工具网关、DeepAgents 与 checkpoint 的串联；仅替换外部模型传输。"""

import pytest
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


async def test_real_tool_agent_chain_and_child_receipt(environment, monkeypatch):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, initial = await start(environment, tools=["rules.list"])
    await AgentWorker(
        database, settings, runtime, persistence, model_override=ScriptedModel()
    ).execute(initial["id"])
    original = AgentWorker.__init__

    def with_transport(self, *args, **kwargs):
        kwargs["model_override"] = ScriptedModel()
        original(self, *args, **kwargs)

    monkeypatch.setattr(AgentWorker, "__init__", with_transport)
    raw = {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "tools",
                    "kind": "tool",
                    "config": {
                        "tool": {
                            "name": "rules.list",
                            "tools": {"builtin": ["rules.list"]},
                            "permissions": {"policy_scope": "tenant"},
                        },
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {},
                },
                {
                    "id": "agent",
                    "kind": "agent",
                    "config": {
                        "agent": {
                            "profile_id": thread["profile_id"],
                            "revision": 1,
                            "task_template": "{message}",
                        },
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"message": "request.message", "tools": "nodes.tools"},
                },
                {"id": "output", "kind": "output", "bindings": {"result": "nodes.agent"}},
            ],
            "edges": [],
        },
    }
    runs = RunService(database, settings)
    parent = await runs.submit_generic(
        GenericRunCommand(
            kind="SIMULATION",
            request_id="workflow-chain",
            business_id="WORKFLOW-TEST",
            scenario="workflow-test",
            payload={"message": "串联节点验证"},
            snapshot=raw,
        ),
        actor,
    )
    await WorkerExecutor(database, settings, runtime).execute(parent.uid, "SIMULATION")
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == parent.uid))
        assert row.status == "SUCCEEDED", row.error
        child_id = row.result["result"]["run_id"]
        child = await session.scalar(select(Run).where(Run.uid == child_id))
        assert child.status == "SUCCEEDED"
        assert child.bundle["profile_revision"] == 1
        assert row.trace[0]["node_id"] == "tools"
        assert row.trace[1]["node_id"] == "agent"
        assert row.trace[1]["input"]["message"] == "串联节点验证"
        assert "tools" in row.trace[1]["input"]


async def test_published_policy_node_executes_fixed_version(environment):
    from test_core import published

    database, settings, runtime, persistence, actor = environment
    policy, _ = await published((database, settings, actor))
    raw = {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "policy",
                    "kind": "policy",
                    "config": {
                        "policy": {"policy_id": policy.uid, "version": 1},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {},
                },
                {
                    "id": "output",
                    "kind": "output",
                    "bindings": {"score": "nodes.policy.result.score"},
                },
            ],
            "edges": [],
        },
    }
    parent = await RunService(database, settings).submit_generic(
        GenericRunCommand(
            kind="SIMULATION",
            request_id="fixed-policy-node",
            business_id="WORKFLOW-POLICY-TEST",
            scenario="workflow-policy-test",
            payload={"business_id": "WORKFLOW-POLICY-TEST"},
            snapshot=raw,
        ),
        actor,
    )
    await WorkerExecutor(database, settings, runtime).execute(parent.uid, "SIMULATION")
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == parent.uid))
        assert row.status == "SUCCEEDED", row.error
        assert row.result == {"score": 1}
        child = await session.scalar(select(Run).where(Run.uid == row.trace[0]["output"]["run_id"]))
        assert child.policy_version == 1
        assert child.business_id == "WORKFLOW-POLICY-TEST"


async def test_parent_continues_after_agent_confirmation_without_queue_slot(
    environment, monkeypatch
):
    """父执行器保持运行，子 Agent 拒绝确认后由同一原 Worker 恢复，不依赖空闲队列槽。"""
    import asyncio

    from agent_platform.modules.agents.schemas import ResumeAgentCommand
    from agent_platform.modules.runs.models import RunSnapshot

    database, settings, runtime, persistence, actor = environment
    conversations, thread, initial = await start(environment, tools=["rules.publish"])
    await conversations.cancel(initial["id"], actor)
    original = AgentWorker.__init__

    def with_transport(self, *args, **kwargs):
        kwargs["model_override"] = ScriptedModel(action="rules_publish")
        original(self, *args, **kwargs)

    monkeypatch.setattr(AgentWorker, "__init__", with_transport)
    raw = {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "agent",
                    "kind": "agent",
                    "config": {
                        "agent": {"profile_id": thread["profile_id"], "revision": 1},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"message": "request.message"},
                },
                {"id": "output", "kind": "output", "bindings": {"result": "nodes.agent"}},
            ],
            "edges": [],
        },
    }
    parent = await RunService(database, settings).submit_generic(
        GenericRunCommand(
            kind="SIMULATION",
            request_id="workflow-confirm",
            business_id="WORKFLOW-CONFIRM",
            scenario="workflow-confirm",
            payload={"message": "需人工确认"},
            snapshot=raw,
        ),
        actor,
    )
    task = asyncio.create_task(
        WorkerExecutor(database, settings, runtime).execute(parent.uid, "SIMULATION")
    )
    try:
        child_id = None
        for _ in range(200):
            async with database.sessions() as session:
                child_id = await session.scalar(
                    select(Run.uid)
                    .join(RunSnapshot, RunSnapshot.run_id == Run.id)
                    .join(AgentRun, AgentRun.run_id == Run.id)
                    .where(
                        Run.tenant_id == actor.tenant_id,
                        AgentRun.writer_stopped.is_(True),
                        Run.status == "WAITING_APPROVAL",
                        RunSnapshot.snapshot_key == "workflow:parent",
                        RunSnapshot.payload["run_id"].as_string() == parent.uid,
                    )
                )
            if child_id:
                break
            if task.done():
                await task
                break
            await asyncio.sleep(0.025)
        assert child_id is not None
        await conversations.resume(child_id, ResumeAgentCommand(decision="reject"), actor)
        await asyncio.wait_for(task, timeout=8)
        async with database.sessions() as session:
            result = await session.scalar(select(Run).where(Run.uid == parent.uid))
            assert result.status == "SUCCEEDED", result.error
            assert result.result["result"]["run_id"] == child_id
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
