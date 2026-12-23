"""兼容维护入口。仅对显式选择的应用库在迁移锁内幂等重算，常规部署由启动自动执行。"""

import asyncio

from asyncmy.errors import Error as MySQLError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.bootstrap.backfill import Backfill
from agent_platform.bootstrap.config import MigrationOptions
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.engine import application_engine
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.schema import SchemaError, explicit_url


async def main() -> None:
    """操作前先停止旧写入进程，逐批提交后释放连接。"""
    options = MigrationOptions()
    engine = application_engine(
        explicit_url("AGENT_PLATFORM_DATABASE_URL"),
        pool_size=1,
        overflow=0,
        statement_timeout=options.database_statement_timeout_seconds,
    )
    try:
        async with migration_lock(engine, options.database_migration_lock_seconds) as connection:
            await Backfill.apply(connection)
    finally:
        await engine.dispose()


def run() -> None:
    """仅输出安全分类，不打印连接地址、参数或含正文的底层异常。"""
    try:
        asyncio.run(main())
    except ValidationError:
        raise SystemExit("历史回填配置无效，请核对数据库预算") from None
    except (SQLAlchemyError, MySQLError, SchemaError, OSError) as error:
        raise SystemExit(
            f"历史回填失败，请检查数据库和权限，错误号 {DatabaseErrors.code(error)}"
        ) from None


if __name__ == "__main__":
    run()
