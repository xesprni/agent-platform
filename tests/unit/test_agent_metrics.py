"""SDK 观测替身验证：异常传播、固定标签、列表活动耗时及显式关闭。"""

import asyncio

import pytest
from langgraph.checkpoint.mysql.asyncmy import AsyncMySaver

from agent_platform.adapters.agent_runtime.checkpoint_metrics import ObservedAsyncMySaver
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability import agent
from agent_platform.shared.observability.agent import ToolCallMetrics
from agent_platform.shared.observability.contracts import MetricName, ProcessRole
from agent_platform.shared.observability.registry import ProcessMetrics


def recorder():
    return ProcessMetrics(role=ProcessRole.WORKER, instrumented=frozenset(MetricName))


@pytest.mark.parametrize(
    "failure,outcome",
    [
        (None, "success"),
        (RuntimeError("private-message"), "error"),
        (TimeoutError("private-message"), "timeout"),
        (asyncio.CancelledError(), "cancelled"),
        (DomainError("PRIVATE_CODE", "private-message", 403), "rejected"),
    ],
)
def test_tool_span_preserves_exceptions_without_secret_labels(failure, outcome):
    metrics = recorder()
    observer = ToolCallMetrics(metrics)

    def invoke():
        with observer.call("mcp_private-name"):
            if failure is not None:
                raise failure

    if failure is None:
        invoke()
    else:
        with pytest.raises(type(failure)) as caught:
            invoke()
        assert caught.value is failure
    entries = metrics.snapshot().series
    assert {entry.name for entry in entries} == {MetricName.TOOL_CALLS, MetricName.TOOL_SECONDS}
    assert all(entry.labels == ("mcp", outcome) and entry.count == 1 for entry in entries)
    assert "private" not in metrics.snapshot().model_dump_json()


def test_returned_error_and_unknown_names_are_bounded():
    metrics = recorder()
    observer = ToolCallMetrics(metrics)
    for index in range(500):
        with observer.call(f"unknown-private-{index}") as observation:
            observation.mark_error()
    assert len(metrics.snapshot().series) == 2
    assert all(
        entry.labels == ("other", "error") and entry.count == 500
        for entry in metrics.snapshot().series
    )
    assert {
        observer.family(name).value
        for name in ("rules_publish", "doris_query", "mcp_private", "read_file", "unknown")
    } == {"rules", "doris", "mcp", "files", "other"}


@pytest.mark.parametrize(
    "operation,arguments",
    [
        ("aget_tuple", ({"configurable": {"thread_id": "private"}},)),
        ("aput", ({}, {}, {}, {})),
        ("aput_writes", ({}, [("private", "value")], "private-task", "private-path")),
        ("adelete_thread", ("private-thread",)),
    ],
)
@pytest.mark.parametrize(
    "failure,outcome",
    [
        (None, "success"),
        (RuntimeError("private"), "error"),
        (TimeoutError(), "timeout"),
        (asyncio.CancelledError(), "cancelled"),
    ],
)
async def test_saver_delegates_each_operation_and_preserves_failure(
    monkeypatch, operation, arguments, failure, outcome
):
    returned = object()

    async def delegated(self, *args):
        assert args == arguments
        if failure is not None:
            raise failure
        return returned

    monkeypatch.setattr(AsyncMySaver, operation, delegated)
    metrics = recorder()
    saver = ObservedAsyncMySaver(object(), metrics=metrics)
    if failure is None:
        result = await getattr(saver, operation)(*arguments)
        assert result is (returned if operation in {"aget_tuple", "aput"} else None)
    else:
        with pytest.raises(type(failure)) as caught:
            await getattr(saver, operation)(*arguments)
        assert caught.value is failure
    labels = {
        "aget_tuple": "get",
        "aput": "put",
        "aput_writes": "put_writes",
        "adelete_thread": "delete",
    }
    assert all(
        entry.labels == (labels[operation], outcome) and entry.count == 1
        for entry in metrics.snapshot().series
    )
    assert "private" not in metrics.snapshot().model_dump_json()


@pytest.mark.parametrize("ending", ["exhausted", "closed", "cancelled", "error"])
async def test_list_closes_sdk_generator_and_excludes_consumer_pause(monkeypatch, ending):
    clock = [0.0]
    closed = []
    item = object()

    async def delegated(self, config, *, filter, before, limit):
        assert config == {"private": True} and filter == {"private": True}
        assert before is None and limit == 2
        try:
            clock[0] += 0.25
            yield item
            clock[0] += 0.25
            if ending == "cancelled":
                raise asyncio.CancelledError()
            if ending == "error":
                raise RuntimeError("private")
        finally:
            closed.append(True)
            clock[0] += 0.125

    monkeypatch.setattr(AsyncMySaver, "alist", delegated)
    monkeypatch.setattr(agent, "monotonic", lambda: clock[0])
    metrics = recorder()
    saver = ObservedAsyncMySaver(object(), metrics=metrics)
    iterator = saver.alist({"private": True}, filter={"private": True}, limit=2)
    assert await anext(iterator) is item
    clock[0] += 1000  # 消费者处理间隔不属于 SDK 活动秒。
    if ending == "closed":
        await iterator.aclose()
    elif ending == "exhausted":
        with pytest.raises(StopAsyncIteration):
            await anext(iterator)
    else:
        with pytest.raises(asyncio.CancelledError if ending == "cancelled" else RuntimeError):
            await anext(iterator)
    assert closed == [True]
    outcome = {"closed": "cancelled", "exhausted": "success"}.get(ending, ending)
    entries = metrics.snapshot().series
    assert len(entries) == 2 and all(entry.labels == ("list", outcome) for entry in entries)
    elapsed = next(entry.total for entry in entries if entry.name == MetricName.CHECKPOINT_SECONDS)
    assert elapsed == (0.375 if ending == "closed" else 0.625)
