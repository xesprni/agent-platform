"""控制循环维护任务的频率、分页与错误隔离，不连接网络。"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from langgraph.store.memory import InMemoryStore

from agent_platform.entrypoints.worker import celery_app
from agent_platform.entrypoints.worker.execution import ProcessWorker


async def test_memory_cleanup_is_bounded_periodic_and_failure_isolated(monkeypatch) -> None:
    store = InMemoryStore()
    now = datetime.now(UTC)
    for index in range(3):
        await store.aput(
            ("agent_memory", "test"),
            str(index),
            {"expires_at": (now - timedelta(days=1)).isoformat()},
        )
    await store.aput(
        ("another_namespace",), "keep", {"expires_at": (now - timedelta(days=1)).isoformat()}
    )
    worker = ProcessWorker()
    persistence = AsyncMock(return_value=SimpleNamespace(store=store))
    monkeypatch.setattr(worker, "agent_persistence", persistence)
    monkeypatch.setattr(celery_app.options, "memory_cleanup_batch_size", 2)
    try:
        first = await celery_app._cleanup_memory(worker)
        assert first == {"memory_scanned": 2, "memory_deleted": 2}
        assert len(await store.asearch(("agent_memory",))) == 1
        assert await store.aget(("another_namespace",), "keep") is not None
        assert await celery_app._cleanup_memory(worker) == {
            "memory_scanned": 0,
            "memory_deleted": 0,
        }
        assert persistence.await_count == 1
        worker.memory_cleanup_next_at = 0
        assert await celery_app._cleanup_memory(worker) == {
            "memory_scanned": 1,
            "memory_deleted": 1,
        }
        worker.memory_cleanup_next_at = 0
        persistence.side_effect = RuntimeError("temporary store unavailable")
        assert await celery_app._cleanup_memory(worker) == {
            "memory_scanned": 0,
            "memory_deleted": 0,
        }
        assert worker.memory_cleanup_next_at > 0
    finally:
        worker.loop.close()
