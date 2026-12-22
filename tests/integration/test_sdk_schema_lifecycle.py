"""在明确指定的独占空库中验证 SDK 初始化、同库锁和损坏回执保护。

设置 AGENT_PLATFORM_SDK_SCHEMA_TEST_URL 指向单独的空 MySQL 8 库执行。测试不清理目标：
保留已有业务数据的验证和模拟不完整结构都仅操作本测试创建的状态。
"""

import asyncio
import os
from uuid import uuid4

import pytest
from asyncmy import Connection
from langgraph.store.mysql.asyncmy import AsyncMyStore
from sqlalchemy import Integer, column, delete, func, inspect, select, table
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from agent_platform.bootstrap.schema import SchemaDefaults, explicit_url
from agent_platform.bootstrap.sdk_schema import (
    SdkSchemaReport,
    SdkSchemaService,
    SdkSchemaSettings,
    SdkSchemaState,
)
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def _session_settings(engine: AsyncEngine) -> tuple[int, str, bool]:
    async with engine.connect() as connection:
        raw = await connection.get_raw_connection()
        assert isinstance(raw.driver_connection, Connection)
        identity = (await connection.execute(select(func.connection_id()))).scalar_one()
        return (
            identity,
            await connection.get_isolation_level(),
            raw.driver_connection.get_autocommit(),
        )


async def test_sdk_component_concurrency_retries_and_partial_receipts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if "AGENT_PLATFORM_SDK_SCHEMA_TEST_URL" not in os.environ:
        pytest.skip("需要独占的空 MySQL 8 测试库")
    engine = create_async_engine(explicit_url("AGENT_PLATFORM_SDK_SCHEMA_TEST_URL"), hide_parameters=True)
    first = SdkSchemaService(engine)
    peer = SdkSchemaService(engine, SdkSchemaSettings(lock_wait_seconds=0))
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(lambda c: inspect(c).get_table_names()) == []
        initial = await first.inspect()
        assert initial.state is SdkSchemaState.NEEDS_INITIALIZATION
        assert set(initial.missing_tables) == SchemaDefaults.SDK_TABLES
        assert initial.metrics.present_tables == 0
        assert initial.metrics.required_tables == len(SchemaDefaults.SDK_TABLES)
        assert (
            initial.metrics.checkpoint_readable is False and initial.metrics.store_readable is False
        )

        # 模拟已安装 Store 的环境，缺少的 Checkpointer 可以独立补齐。
        uri = engine.url.render_as_string(hide_password=False)
        namespace, key = ("component_lifecycle_test",), str(uuid4())
        async with AsyncMyStore.from_conn_string(uri) as store:
            await store.setup()
            await store.aput(namespace, key, {"preserve": True})
        partial = await first.inspect()
        assert partial.state is SdkSchemaState.NEEDS_INITIALIZATION
        assert partial.metrics.present_tables == 2
        assert (
            partial.metrics.checkpoint_readable is False and partial.metrics.store_readable is True
        )
        assert set(partial.missing_tables) == SchemaDefaults.SDK_TABLES - {
            "store",
            "store_migrations",
        }

        # 阻塞在锁内、执行真实 DDL 之前，验证另一会话无法进入同一初始化过程。
        entered = asyncio.Event()
        resume = asyncio.Event()
        original = first._initialize_locked

        async def hold(connection: AsyncConnection) -> SdkSchemaReport:
            entered.set()
            await resume.wait()
            return await original(connection)

        monkeypatch.setattr(first, "_initialize_locked", hold)
        task = asyncio.create_task(first.initialize())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            assert (await peer.inspect()).state is SdkSchemaState.INITIALIZING
            with pytest.raises(DomainError, match="其他实例") as busy:
                await peer.initialize()
            assert busy.value.code == "SDK_INITIALIZATION_BUSY"
        finally:
            resume.set()
            await task
        assert task.result().state is SdkSchemaState.READY
        ready = await peer.inspect()
        assert ready.state is SdkSchemaState.READY
        assert ready.metrics.present_tables == ready.metrics.required_tables
        assert ready.metrics.checkpoint_readable is True and ready.metrics.store_readable is True

        async with AsyncMyStore.from_conn_string(uri) as store:
            assert (await peer.initialize()).state is SdkSchemaState.READY
            preserved = await store.aget(namespace, key)
            assert preserved is not None and preserved.value == {"preserve": True}

        # 独占单连接池模拟 API 的 READ COMMITTED，确认 SDK 归还同一物理连接且恢复事务配置。
        shared_pool = create_async_engine(
            engine.url, pool_size=1, max_overflow=0, isolation_level="READ COMMITTED"
        )
        try:
            before = await _session_settings(shared_pool)
            assert before[1:] == ("READ COMMITTED", False)
            service = SdkSchemaService(shared_pool)
            assert (await service.inspect()).state is SdkSchemaState.READY
            assert await _session_settings(shared_pool) == before
            assert (await service.initialize()).state is SdkSchemaState.READY
            assert await _session_settings(shared_pool) == before
        finally:
            await shared_pool.dispose()

        # 模拟一次 DDL 已提交、最后一条版本回执丢失；不得自动重放或伪造回执。
        ledger = table("store_migrations", column("v", Integer))
        last = len(AsyncMyStore.MIGRATIONS) - 1
        async with engine.begin() as connection:
            await connection.execute(delete(ledger).where(ledger.c.v == last))
        report = await first.inspect()
        assert report.state is SdkSchemaState.INCONSISTENT
        assert report.metrics.present_tables == report.metrics.required_tables
        assert report.metrics.checkpoint_readable is None and report.metrics.store_readable is None
        assert "store_migrations" in report.detail
        with pytest.raises(DomainError) as drift:
            await peer.initialize()
        assert drift.value.code == "SDK_SCHEMA_INCONSISTENT"
        async with engine.connect() as connection:
            assert last not in (await connection.scalars(select(ledger.c.v))).all()
    finally:
        await engine.dispose()
