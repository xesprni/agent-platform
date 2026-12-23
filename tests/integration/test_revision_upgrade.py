"""从 0380a61 原镜像真实建库和写入后运行，显式标记的一次性回环库才可升级。"""

import asyncio
import os
from hashlib import sha256

import pytest
from sqlalchemy import event, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from test_startup_migrations import _assert_history, _history

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.adapters.agent_runtime.sqlserver_models import MemoryItem
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.migration_plan import MigrationRecord, revisions
from agent_platform.bootstrap.migrations import SchemaMigrator
from agent_platform.bootstrap.schema import SchemaError

pytestmark = pytest.mark.integration


async def test_original_receipts_and_graph_survive_retry() -> None:
    """用原镜像写 legacy7 的旧通道、未决写入和中文记忆。首次 v7 人为中断，重试不得丢失。"""
    target = os.getenv("AGENT_PLATFORM_ORIGINAL_REVISION_DATABASE")
    if not target:
        pytest.skip("仅用于从原版镜像预装 v6 的独立验收库")
    settings = Settings(_env_file=None)
    url = make_url(settings.database_url)
    assert (
        url.host == "127.0.0.1"
        and url.database == target
        and target.startswith("ap_trial_")
        and "dsn" not in url.query
    )
    db = Database(settings)
    sqlserver = db.engine.dialect.name == "mssql"
    statement = select(
        MigrationRecord.version, MigrationRecord.checksum, MigrationRecord.executed_at
    ).order_by(MigrationRecord.version)

    async def records():
        async with db.sessions() as session:
            return (await session.execute(statement)).all()

    async def layout():
        async with db.engine.connect() as conn:
            return await conn.run_sync(
                lambda sync: (
                    inspect(sync).get_pk_constraint("lg_write"),
                    [c["name"] for c in inspect(sync).get_columns("lg_store")],
                    {i["name"]: i["column_names"] for i in inspect(sync).get_indexes("lg_store")},
                )
            )

    try:
        original = await records()
        assert len(original) == 6
        assert [r.checksum for r in original] == [
            step.checksum for step in revisions(sqlserver)[:6]
        ]
        if sqlserver:
            old, columns, _ = await layout()
            assert old["constrained_columns"] == [
                "task_id",
                "position",
                "thread_id",
                "namespace_hash",
                "checkpoint_id",
            ]
            assert "namespace_hash" not in columns

        # 历史业务正文与 v6 SDK 表共同存在时，不能先标记最新或遗漏任一类回填。
        history = await _history(db)
        with pytest.raises(SchemaError, match="迁移尚未完成"):
            await SchemaMigrator(db.engine, 0).preflight()

        def interrupt(conn, cursor, sql, parameters, context, executemany):
            if (
                "CREATE INDEX ix_lg_store_namespace_updated"
                if sqlserver
                else "INSERT INTO schema_migration"
            ) in sql:
                raise SQLAlchemyError("测试中断")

        event.listen(db.engine.sync_engine, "before_cursor_execute", interrupt)
        try:
            with pytest.raises(SchemaError, match="projection_and_state"):
                await db.prepare()
        finally:
            event.remove(db.engine.sync_engine, "before_cursor_execute", interrupt)
        assert await records() == original
        if sqlserver:
            assert (await layout())[0] == old
        await asyncio.gather(db.prepare(), db.prepare())
        upgraded = await records()
        assert len(upgraded) == 7 and upgraded[:6] == original
        await db.prepare()
        assert await records() == upgraded
        await _assert_history(db, history)
        await SchemaMigrator(db.engine, 0).preflight()
        if sqlserver:
            pk, columns, indexes = await layout()
            assert pk["name"] == "pk_lg_write" and pk["constrained_columns"] == [
                "thread_id",
                "namespace_hash",
                "checkpoint_id",
                "task_id",
                "position",
            ]
            assert "namespace_hash" in columns
            assert indexes["ix_lg_store_namespace_updated"] == [
                "namespace_hash",
                "updated_at",
                "identity_hash",
            ]
            async with db.sessions() as session:
                item = (await session.scalars(select(MemoryItem))).one()
                assert item.namespace_hash == sha256(item.namespace.encode()).digest()
        async with AgentPersistenceFactory(PersistenceOptions.from_settings(settings)) as state:
            assert state.checkpointer and state.store
            restored = await state.checkpointer.aget_tuple(
                {"configurable": {"thread_id": "legacy7", "checkpoint_ns": "旧版"}}
            )
            assert restored and restored.metadata["step"] == 42
            assert restored.checkpoint["channel_values"] == {"v": "旧通道"}
            assert restored.pending_writes == [("legacy-task", "v", "未决写入")]
            assert (await state.store.aget(("legacy", "中文"), "x")).value == {"v": "旧记忆"}
    finally:
        await db.close()
