"""会话级数据库迁移锁。锁内允许多次提交，绝不在掉线后换连接续跑。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
from math import ceil
from typing import Final

from sqlalchemy import DDL, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from agent_platform.bootstrap.schema import SchemaError


class MigrationLockBusyError(SchemaError):
    """会话锁正由其他实例持有，数据库结构本身未判定为异常。"""


class MigrationLockLostError(SchemaError):
    """获取或释放结果不可信，必须放弃当前物理会话。"""


LOCK_DRIVER_MARGIN_SECONDS: Final = 5


@asynccontextmanager
async def statement_budget(
    connection: AsyncConnection, seconds: int | None, *, extend: bool = False
) -> AsyncIterator[None]:
    """临时调整独占连接随后创建的 ODBC 游标预算，正常归池前还原。0 表示无限制。"""
    if seconds is None or connection.dialect.name != "mssql":
        yield
        return
    driver = (await connection.get_raw_connection()).driver_connection
    if driver is None or driver.closed:
        raise MigrationLockLostError("持有数据库迁移锁的连接已断开")
    raw = driver._conn
    previous = raw.timeout
    target = max(previous, seconds) if extend and previous > 0 else seconds
    if (extend and previous == 0) or target == previous:
        yield
        return
    raw.timeout = target
    try:
        yield
    finally:
        if not connection.invalidated and not driver.closed:
            raw.timeout = previous


async def _applock(connection: AsyncConnection, *, acquire: bool, seconds: float) -> int:
    """固定数据库作用域的资源；存储过程返回值通过同一批次读取，毫秒超时由服务端预算计算。"""
    call = "sp_getapplock" if acquire else "sp_releaseapplock"
    options = f", @LockMode='Exclusive', @LockTimeout={int(seconds * 1000)}" if acquire else ""
    command = DDL(
        f"SET NOCOUNT ON; DECLARE @result INT; EXEC @result=sys.{call} "
        f"@Resource=N'agent-platform-schema', @LockOwner='Session'{options}; SET NOCOUNT OFF; SELECT @result"
    )
    return (await connection.execute(command)).scalar_one()


@asynccontextmanager
async def migration_lock(
    engine: AsyncEngine,
    seconds: int,
    *,
    deadline: float | None = None,
    statement_timeout: int | None = None,
) -> AsyncIterator[AsyncConnection]:
    """持锁连接独占至释放。取消、回滚失败或锁状态未知时销毁物理连接，禁止带锁入池。"""
    sqlserver = engine.dialect.name == "mssql"
    if seconds < 0 or (not sqlserver and not engine.url.database):
        raise SchemaError("迁移锁等待时间不能为负且 MySQL 必须指定数据库")
    name = "ap-schema-" + sha256((engine.url.database or "").casefold().encode()).hexdigest()[:48]
    async with engine.connect() as connection:
        try:
            if sqlserver:
                # ODBC 取消不会中止正在运行的驱动线程。扣除建连耗时，将 SDK 总预算的
                # 剩余秒数同时交给服务端，避免取消后销毁连接仍等待完整的争锁窗口。
                wait = float(seconds)
                if deadline is not None:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise TimeoutError
                    wait = min(wait, remaining)
                async with statement_budget(
                    connection, ceil(wait) + LOCK_DRIVER_MARGIN_SECONDS, extend=True
                ):
                    result = await _applock(connection, acquire=True, seconds=wait)
                if result == -1 and wait < seconds:
                    raise TimeoutError
                if result == -1:
                    raise MigrationLockBusyError("获取数据库迁移锁超时")
                if result not in (0, 1):
                    raise MigrationLockLostError("获取数据库迁移锁失败")
            else:
                acquired = await connection.scalar(select(func.get_lock(name, seconds)))
                if acquired == 0:
                    raise MigrationLockBusyError("获取数据库迁移锁超时")
                if acquired != 1:
                    raise MigrationLockLostError("获取数据库迁移锁失败")
            await connection.commit()
            async with statement_budget(connection, statement_timeout):
                yield connection
            if connection.invalidated:
                raise MigrationLockLostError("持有数据库迁移锁的连接已断开")
            await _release(connection, name, sqlserver)
        except BaseException:
            # 异常时由物理断开释放锁，不再向不确定的会话发送 SQL，也不覆盖原异常。
            with suppress(BaseException):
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
        raise MigrationLockLostError("释放数据库迁移锁失败")
    await connection.commit()
