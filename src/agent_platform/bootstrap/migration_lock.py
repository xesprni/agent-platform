"""会话级数据库迁移锁。锁内允许多次提交，绝不在掉线后换连接续跑。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256

from sqlalchemy import DDL, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from agent_platform.bootstrap.schema import SchemaError


async def _applock(connection: AsyncConnection, *, acquire: bool, seconds: int) -> int:
    """固定数据库作用域的资源；存储过程返回值通过同一批次读取，超时仅来自整数配置。"""
    call = "sp_getapplock" if acquire else "sp_releaseapplock"
    options = f", @LockMode='Exclusive', @LockTimeout={int(seconds) * 1000}" if acquire else ""
    command = DDL(
        f"DECLARE @result INT; EXEC @result=sys.{call} "
        f"@Resource=N'agent-platform-schema', @LockOwner='Session'{options}; SELECT @result"
    )
    return (await connection.execute(command)).scalar_one()


@asynccontextmanager
async def migration_lock(engine: AsyncEngine, seconds: int) -> AsyncIterator[AsyncConnection]:
    """持锁连接独占至释放。取消、回滚失败或锁状态未知时销毁物理连接，禁止带锁入池。"""
    sqlserver = engine.dialect.name == "mssql"
    name = "ap-schema-" + sha256((engine.url.database or "").casefold().encode()).hexdigest()[:48]
    async with engine.connect() as connection:
        try:
            if sqlserver:
                acquired = await _applock(connection, acquire=True, seconds=seconds) in (0, 1)
            else:
                acquired = await connection.scalar(select(func.get_lock(name, seconds))) == 1
            if not acquired:
                raise SchemaError("获取数据库迁移锁失败或超时")
            await connection.commit()
            try:
                yield connection
                if connection.invalidated:
                    raise SchemaError("持有数据库迁移锁的连接已断开")
            finally:
                if not connection.invalidated:
                    await _release(connection, name, sqlserver)
        except BaseException:
            await connection.invalidate()
            raise


async def _release(connection: AsyncConnection, name: str, sqlserver: bool) -> None:
    """回滚可能尚在运行的步骤后释放会话锁，检查服务器结果。"""
    await connection.rollback()
    if sqlserver:
        released = await _applock(connection, acquire=False, seconds=0) == 0
    else:
        released = await connection.scalar(select(func.release_lock(name))) == 1
    if not released:
        raise SchemaError("释放数据库迁移锁失败")
    await connection.commit()
