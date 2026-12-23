"""兼容维护入口。仅对显式选择的应用库在迁移锁内幂等重算，常规部署由启动自动执行。"""

import asyncio

from agent_platform.bootstrap.backfill import Backfill
from agent_platform.bootstrap.config import MigrationOptions
from agent_platform.bootstrap.engine import application_engine
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.schema import explicit_url


async def main() -> None:
    """操作前先停止旧写入进程，逐批提交后释放连接。"""
    options = MigrationOptions()
    engine = application_engine(
        explicit_url("AGENT_PLATFORM_DATABASE_URL"), pool_size=1, overflow=0
    )
    try:
        async with migration_lock(engine, options.database_migration_lock_seconds) as connection:
            await Backfill.apply(connection)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
