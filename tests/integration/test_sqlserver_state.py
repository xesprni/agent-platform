"""真实 SQL Server 预迁移隔离库的就绪和 SDK 恢复验证。"""

import asyncio
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, TypedDict
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import ListNamespacesOp, MatchCondition
from langgraph.types import Command, interrupt
from sqlalchemy import event, update
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.adapters.agent_runtime.sqlserver_models import MemoryItem
from agent_platform.adapters.agent_runtime.sqlserver_store import SqlServerStore
from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaSettings
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import CheckpointOperation, MetricsRecorder

pytestmark = pytest.mark.integration


def _isolated() -> Settings:
    target = os.getenv("AGENT_PLATFORM_TEST_SQLSERVER_DATABASE")
    if not target:
        pytest.skip("需显式 SQL Server 本机隔离数据库")
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mssql+aioodbc" and url.host == "127.0.0.1" and url.port == 1433
    assert url.database == target and target.startswith("ap_") and "dsn" not in url.query
    return settings


async def test_sqlserver_sdk_and_ready() -> None:
    settings = _isolated()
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


class ReviewState(TypedDict):
    """两个并行节点各追加一条输出，恢复后不能重复已完成节点。"""

    values: Annotated[list[str], list.__add__]


async def test_parallel_interrupt_survives_restart_and_reuses_writes() -> None:
    options = PersistenceOptions.from_settings(_isolated())
    thread = new_id()
    config = {"configurable": {"thread_id": thread}}
    completed = []

    def first(state: ReviewState) -> dict[str, list[str]]:
        completed.append("已完成")
        return {"values": ["已完成"]}

    def approval(state: ReviewState) -> dict[str, list[str]]:
        return {"values": [interrupt("是否继续")]}

    builder = StateGraph(ReviewState)
    builder.add_node("first", first)
    builder.add_node("approval", approval)
    for name in ("first", "approval"):
        builder.add_edge(START, name)
        builder.add_edge(name, END)
    async with AgentPersistenceFactory(options) as state:
        graph = builder.compile(checkpointer=state.checkpointer)
        result = await graph.ainvoke({"values": []}, config)
        assert result["__interrupt__"][0].value == "是否继续"
    async with AgentPersistenceFactory(options) as state:
        assert state.checkpointer
        saved = await state.checkpointer.aget_tuple(config)
        assert saved and saved.pending_writes
        assert any(
            channel == "values" and value == ["已完成"]
            for _, channel, value in saved.pending_writes
        )
        graph = builder.compile(checkpointer=state.checkpointer)
        resumed = await graph.ainvoke(Command(resume="已批准"), config)
        assert sorted(resumed["values"]) == sorted(["已批准", "已完成"])
        assert completed == ["已完成"]
        await state.checkpointer.adelete_thread(thread)


async def test_filtered_list_metadata_projection_keyset_and_metrics() -> None:
    thread = new_id()
    config = {"configurable": {"thread_id": thread, "checkpoint_ns": None}}
    metrics = MagicMock(spec=MetricsRecorder)
    identifier = uuid4()
    async with AgentPersistenceFactory(
        PersistenceOptions.from_settings(_isolated()), metrics=metrics
    ) as state:
        saver = state.checkpointer
        assert saver and state._state_engine
        first = await saver.aput(
            config,
            empty_checkpoint(),
            {"key": True, "none": None, "uuid": identifier, "decimal": Decimal("2.30")},
            {},
        )
        await saver.aput_writes(first, [("a", 1)], "a", "z")
        await saver.aput_writes(first, [("b", 2), ("c", 3)], "z", "a")
        for _ in range(33):
            await saver.aput(config, empty_checkpoint(), {"key": 1}, {})
        sql = []
        event.listen(
            state._state_engine.sync_engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, *args: sql.append(statement),
        )
        assert not [row async for row in saver.alist(config, limit=0)]
        assert not [row async for row in saver.alist({"configurable": {}})]
        assert not sql
        rows = [
            row async for row in saver.alist(config, filter={"key": True, "none": None}, limit=1)
        ]
        assert len(rows) == 1 and rows[0].config == first
        assert rows[0].metadata["uuid"] == str(identifier) and rows[0].metadata["decimal"] == "2.30"
        assert rows[0].pending_writes == [("z", "b", 2), ("z", "c", 3), ("a", "a", 1)]
        assert len(sql) == 4 and all("OFFSET" not in stmt for stmt in sql)
        assert all("content" not in stmt and "attributes" in stmt for stmt in sql[:2])
        assert "lg_checkpoint.content" in sql[2] and "lg_write.content" in sql[3]
        assert not [row async for row in saver.alist(config, filter={"missing": None})]
        assert len([row async for row in saver.alist(config, filter={"key": 1})]) == 33
        assert await saver.aget_tuple(config)
        await saver.adelete_thread(thread)
        operations = [call.args[0].labels.operation for call in metrics.observe.call_args_list]
        assert operations.count(CheckpointOperation.PUT) == 68
        assert operations.count(CheckpointOperation.PUT_WRITES) == 4
        assert (
            operations.count(CheckpointOperation.GET)
            == operations.count(CheckpointOperation.DELETE)
            == 2
        )
        assert operations.count(CheckpointOperation.LIST) == 10


async def test_store_namespace_index_order_strict_filters_and_pagination() -> None:
    root = ("审查", new_id())
    spaces = [root, (*root, "a"), (*root, "a", "x"), (*root, "a0"), (*root, '"')]
    values = [True, 1, 2, 3, "2"]
    async with AgentPersistenceFactory(PersistenceOptions.from_settings(_isolated())) as state:
        store = state.store
        assert isinstance(store, SqlServerStore) and state._state_engine
        for i, value in enumerate(values):
            await store.aput(root, str(i), {"v": value})
        for ns in spaces[1:]:
            await store.aput(ns, "child", {"v": -1})
        digest = sha256(
            json.dumps(root, ensure_ascii=False, separators=(",", ":")).encode()
        ).digest()
        async with store.sessions.begin() as session:
            await session.execute(
                update(MemoryItem)
                .where(MemoryItem.namespace_hash == digest)
                .values(updated_at=datetime.now(UTC).replace(tzinfo=None))
            )
        sql = []
        event.listen(
            state._state_engine.sync_engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, *args: sql.append(statement),
        )
        actual = await store.search_exact(root, limit=10, offset=0)

        def key_hash(key):
            return sha256(
                json.dumps((*root, key), ensure_ascii=False, separators=(",", ":")).encode()
            ).digest()

        assert [row.key for row in actual] == sorted(map(str, range(5)), key=key_hash, reverse=True)
        assert "lg_store.namespace_hash =" in sql[-1] and "lg_store.identity_hash DESC" in sql[-1]
        assert len(await store.asearch(root)) == 9
        for op, expected in [
            ({"$eq": 1}, {"1"}),
            ({"$eq": True}, {"0"}),
            ({"$ne": 2}, {"0", "1", "3", "4"}),
            ({"$gt": 1}, {"2", "3"}),
            ({"$gt": 1.5, "$lte": 3.0}, {"2", "3"}),
            ({"$gte": 1.0, "$lt": 2.5}, {"1", "2"}),
            ({"$gte": 2}, {"2", "3"}),
            ({"$lt": 2}, {"1"}),
            ({"$lte": 2}, {"1", "2"}),
            ({"$gte": 1, "$lt": 3}, {"1", "2"}),
        ]:
            rows = await store.asearch(root, filter={"v": op})
            assert {row.key for row in rows if row.namespace == root} == expected
        rows = await store.asearch(root, filter={"v": {"$gte": 1}}, offset=1, limit=1)
        assert [row.key for row in rows] == [r.key for r in actual if r.key in ("1", "2", "3")][1:2]
        assert await store.alist_namespaces(prefix=root, suffix=()) == sorted(spaces)
        assert await store.alist_namespaces(prefix=root, offset=1, limit=2) == sorted(spaces)[1:3]
        assert await store.alist_namespaces(prefix=root, max_depth=3) == sorted(
            set(ns[:3] for ns in spaces)
        )
        result = await store.abatch(
            [ListNamespacesOp((MatchCondition("prefix", root), MatchCondition("suffix", ())))]
        )
        assert result == [sorted(spaces)]
        with pytest.raises(ValueError, match="前缀"):
            await store.abatch([ListNamespacesOp((MatchCondition("invalid", ()),))])
        for i in range(5):
            await store.adelete(root, str(i))
        for ns in spaces[1:]:
            await store.adelete(ns, "child")


async def test_sdk_budget_also_bounds_driver_app_lock_wait() -> None:
    """真实阻塞 sp_getapplock，异步取消后底层 ODBC 也须及时退出。"""
    db = Database(_isolated())
    settings = SdkSchemaSettings(initialize_timeout_seconds=0.4, lock_wait_seconds=5)
    try:
        async with migration_lock(db.engine, 1):
            start = asyncio.get_running_loop().time()
            with pytest.raises(DomainError) as failure:
                await SdkSchemaService(db.engine, settings).initialize()
            assert failure.value.code == "SDK_INITIALIZATION_FAILED"
            assert asyncio.get_running_loop().time() - start < 2.5
        async with migration_lock(db.engine, 1):
            pass
    finally:
        await db.close()


async def test_driver_budgets_busy_loss_and_cancellation() -> None:
    """短查询一秒，争锁四秒，迁移十七秒。逐次观察物理连接并验证归池还原。"""
    settings = _isolated().model_copy(
        update={
            "database_statement_timeout_seconds": 1,
            "state_statement_timeout_seconds": 1,
            "database_migration_statement_timeout_seconds": 17,
            "db_pool_size": 1,
            "db_max_overflow": 0,
        }
    )
    owner = Database(settings)
    client = Database(settings)
    clock = asyncio.get_running_loop().time
    observed = []
    waiting = asyncio.Event()

    def capture(connection, cursor, statement, *args):
        timeout = connection.connection.driver_connection._conn.timeout
        if "sp_getapplock" in statement:
            waiting.set()
            observed.append(("acquire", timeout))
        elif "sp_releaseapplock" in statement:
            observed.append(("release", timeout))
        else:
            observed.append(("query", timeout))

    async def check_returned(engine):
        async with engine.connect() as conn:
            assert (await conn.get_raw_connection()).driver_connection._conn.timeout == 1

    async def contender(wait):
        async with migration_lock(client.engine, wait, statement_timeout=17) as conn:
            assert (await conn.get_raw_connection()).driver_connection._conn.timeout == 17

    try:
        event.listen(client.engine.sync_engine, "before_cursor_execute", capture)
        await client.prepare()
        assert observed and set(observed) == {("query", 17)}
        await check_returned(client.engine)
        async with migration_lock(owner.engine, 1):
            task = asyncio.create_task(contender(4))
            await asyncio.wait_for(waiting.wait(), 4)
            started = clock()
            await asyncio.sleep(1.3)
            assert not task.done()
        await task
        elapsed = clock() - started
        assert observed[-2:] == [("acquire", 9), ("release", 1)]
        await check_returned(client.engine)
        async with migration_lock(owner.engine, 1):
            sdk = SdkSchemaService(
                client.engine, SdkSchemaSettings(lock_wait_seconds=2, initialize_timeout_seconds=7)
            )
            started = clock()
            with pytest.raises(DomainError) as busy:
                await sdk.initialize()
            busy_seconds = clock() - started
            assert busy_seconds >= 1.8
            assert (busy.value.code, busy.value.status_code, busy.value.message) == (
                "SDK_INITIALIZATION_BUSY",
                409,
                "其他实例正在初始化 SDK，请稍后刷新。",
            )
            waiting.clear()
            pending = asyncio.create_task(contender(15))
            await asyncio.wait_for(waiting.wait(), 4)
            await asyncio.sleep(0.2)
            started = clock()
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            cancelled = clock() - started
            assert cancelled < 3
        await contender(1)

        async def disconnect(connection):
            await connection.invalidate()

        sdk.initialize_on = disconnect
        with pytest.raises(DomainError) as lost:
            await sdk.initialize()
        assert (lost.value.code, lost.value.status_code) == ("SDK_INITIALIZATION_FAILED", 503)
        await contender(1)
        async with AgentPersistenceFactory(PersistenceOptions.from_settings(settings)) as state:
            observed.clear()
            event.listen(state._state_engine.sync_engine, "before_cursor_execute", capture)
            await state.setup()
            assert set(observed) == {("acquire", 35), ("query", 17), ("release", 1)}
            await check_returned(state._state_engine)
        print(
            f"TIMEOUT-wait={elapsed:.2f}s busy409={busy_seconds:.2f}s cancelled={cancelled:.2f}s lost503 setup=17 pool=1"
        )
    finally:
        await client.close()
        await owner.close()


async def test_namespace_cursor_crosses_multiple_pages() -> None:
    """超过两页的命名空间按原始数据库值推进，输出保留元组字典序与分页偏移语义。"""
    root = (new_id(),)
    spaces = [(*root, f"中文{i}", '"') for i in range(205)]
    async with AgentPersistenceFactory(PersistenceOptions.from_settings(_isolated())) as state:
        store = state.store
        assert isinstance(store, SqlServerStore)
        now = datetime.now(UTC).replace(tzinfo=None)
        async with store.sessions.begin() as session:
            for ns in spaces:
                raw = json.dumps(ns, ensure_ascii=False, separators=(",", ":"))
                digest = sha256(raw.encode()).digest()
                session.add(
                    MemoryItem(
                        identity_hash=sha256((raw[:-1] + ',"k"]').encode()).digest(),
                        namespace_hash=digest,
                        namespace=raw,
                        item_key="k",
                        created_at=now,
                        updated_at=now,
                        content='{"v":1.5}',
                    )
                )
        recorded = []
        event.listen(
            state._state_engine.sync_engine,
            "before_cursor_execute",
            lambda conn, cursor, sql, *args: recorded.append(sql),
        )
        assert await store.alist_namespaces(prefix=root, offset=3, limit=202) == sorted(spaces)[3:]
        assert len(recorded) >= 3 and all("OFFSET" not in sql for sql in recorded)
        assert all("lg_store.namespace >" in sql for sql in recorded[1:])
        rows = await store.asearch(spaces[0], filter={"v": {"$gt": 1, "$lt": 2}})
        assert [item.key for item in rows] == ["k"]
        async with store.sessions.begin() as session:
            await session.execute(
                MemoryItem.__table__.delete().where(
                    MemoryItem.namespace.in_(
                        [json.dumps(ns, ensure_ascii=False, separators=(",", ":")) for ns in spaces]
                    )
                )
            )
