"""仅在 0380a61 旧镜像内运行的升级夹具，显式选择空回环库并写入真实 SDK 快照。"""

import asyncio
import os

from langgraph.checkpoint.base import empty_checkpoint
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.migration_plan import MigrationRecord, revisions


async def seed() -> None:
    """仅对指定的一次性空库操作。拒绝用新程序模拟旧回执。"""
    settings = Settings(_env_file=None)
    target = os.environ["AGENT_PLATFORM_ORIGINAL_REVISION_DATABASE"]
    url = make_url(settings.database_url)
    if (
        url.host != "127.0.0.1"
        or url.database != target
        or not target.startswith("ap_trial_")
        or "dsn" in url.query
        or len(revisions(url.get_backend_name() == "mssql")) != 6
    ):
        raise RuntimeError("需要 0380a61 镜像及回环隔离库")
    db = Database(settings)
    try:
        async with db.engine.connect() as connection:
            if await connection.run_sync(lambda sync: inspect(sync).get_table_names()):
                raise RuntimeError("需要空库")
        await db.prepare()
        async with db.sessions() as session:
            rows = (
                await session.scalars(select(MigrationRecord).order_by(MigrationRecord.version))
            ).all()
            print([(r.version, r.checksum) for r in rows])
        options = PersistenceOptions(database_url=settings.database_url)
        async with AgentPersistenceFactory(options) as state:
            assert state.checkpointer and state.store
            config = {"configurable": {"thread_id": "legacy7", "checkpoint_ns": "旧版"}}
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {"v": "旧通道"}
            saved = await state.checkpointer.aput(config, checkpoint, {"step": 42}, {"v": 1})
            await state.checkpointer.aput_writes(saved, [("v", "未决写入")], "legacy-task")
            await state.store.aput(("legacy", "中文"), "x", {"v": "旧记忆"})
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(seed())
