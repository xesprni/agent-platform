"""真实 SQL Server 预迁移隔离库的就绪和 SDK 恢复验证。"""

import asyncio
import os

import httpx
import pytest
from langgraph.checkpoint.base import empty_checkpoint
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id

pytestmark = pytest.mark.integration


async def test_sqlserver_sdk_and_ready() -> None:
    target = os.getenv("AGENT_PLATFORM_TEST_SQLSERVER_DATABASE")
    if not target:
        pytest.skip("需显式 SQL Server 本机隔离数据库")
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mssql+aioodbc" and url.host == "127.0.0.1" and url.port == 1433
    assert url.database == target and target.startswith("ap_") and "dsn" not in url.query
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        ready = await client.get("/health/ready")
        assert (
            ready.status_code == 200
            and ready.json()["database"] == ready.json()["schema"] == "ready"
        )

    options = PersistenceOptions(database_url=settings.database_url)
    thread = new_id()
    config = {"configurable": {"thread_id": thread, "checkpoint_ns": "中文:Agent"}}
    namespace = ("agent_memory", thread, "中文", "A")
    async with AgentPersistenceFactory(options) as state:
        assert state.checkpointer and state.store
        parent = await state.checkpointer.aput(config, empty_checkpoint(), {"step": 1}, {})
        child = await state.checkpointer.aput(parent, empty_checkpoint(), {"step": 2}, {})
        for value in ("第一次", "重复"):
            await state.checkpointer.aput_writes(child, [("result", value)], "task")
        await asyncio.gather(*(state.store.aput(namespace, "同键", {"版本": i}) for i in range(4)))
        await state.store.aput(namespace, "其他", {"版本": "中文" * 5000})
    async with AgentPersistenceFactory(options) as state:
        assert state.checkpointer and state.store
        restored = await state.checkpointer.aget_tuple(config)
        assert restored and restored.pending_writes == [("task", "result", "第一次")]
        assert restored.parent_config == parent
        assert [
            row.config
            async for row in state.checkpointer.alist(config, filter={"step": 1}, before=child)
        ] == [parent]
        assert await state.store.aget((*namespace[:-1], "a"), "同键") is None
        assert len(await state.store.asearch(namespace)) == 2
        assert await state.store.alist_namespaces(prefix=namespace[:-1]) == [namespace]
        assert (await state.store.aget(namespace, "其他")).value == {"版本": "中文" * 5000}
        await state.checkpointer.adelete_thread(thread)
        await state.store.adelete(namespace, "其他")
        await state.store.adelete(namespace, "同键")
        assert await state.checkpointer.aget_tuple(config) is None
