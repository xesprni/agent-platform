"""真实 MySQL 与 LangGraph 的 checkpoint 指标及 Worker 显式装配验证。"""

from typing import TypedDict
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph

from agent_platform.entrypoints.worker.execution import ProcessWorker
from agent_platform.shared.observability.contracts import MetricName

pytestmark = pytest.mark.integration


class CounterState(TypedDict):
    value: int


async def test_real_sdk_worker_records_get_put_writes_list_and_delete():
    worker = ProcessWorker()
    config = {"configurable": {"thread_id": f"metrics-{uuid4()}"}}
    try:
        persistence = await worker.agent_persistence()
        assert worker.runtime is not None
        assert persistence.metrics is worker.runtime.metrics
        saver = persistence.checkpointer
        assert saver is not None
        builder = StateGraph(CounterState)
        builder.add_node("increment", lambda state: {"value": state["value"] + 1})
        builder.add_edge(START, "increment")
        builder.add_edge("increment", END)
        graph = builder.compile(checkpointer=saver)
        try:
            assert (await graph.ainvoke({"value": 4}, config))["value"] == 5
            assert await saver.aget_tuple(config) is not None
            checkpoints = [checkpoint async for checkpoint in saver.alist(config, limit=2)]
            assert len(checkpoints) == 2
        finally:
            await saver.adelete_thread(config["configurable"]["thread_id"])
        assert await saver.aget_tuple(config) is None
        snapshot = worker.runtime.metrics.snapshot()
        calls = {
            entry.labels: entry.count
            for entry in snapshot.series
            if entry.name == MetricName.CHECKPOINT_CALLS
        }
        assert set(calls) == {
            (op, "success") for op in ("get", "put", "put_writes", "list", "delete")
        }
        assert all(value > 0 for value in calls.values())
        assert calls[("list", "success")] == calls[("delete", "success")] == 1
        assert {
            entry.labels: entry.count
            for entry in snapshot.series
            if entry.name == MetricName.CHECKPOINT_SECONDS
        } == calls
        assert snapshot.diagnostics.rejected == 0
        assert config["configurable"]["thread_id"] not in snapshot.model_dump_json()
    finally:
        await worker.close()
        worker.loop.close()
