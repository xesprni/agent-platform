"""持久限流和受理门共用的仅缺失时插入。调用方控制整个扣减或受理事务。"""

from collections.abc import Sequence

from sqlalchemy import insert, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from agent_platform.bootstrap.sqlserver import LockHints


async def ensure_rows(
    session: AsyncSession, key: InstrumentedAttribute[str], rows: Sequence[dict[str, object]]
) -> None:
    """按主键有序锁定。已有余额、时间与计数不得重置，也不能在争用时另开事务。

    SQL Server HOLDLOCK 对缺失键持有范围锁，UPDLOCK 防止并发读后升级死锁；
    MySQL 沿用 ON DUPLICATE KEY UPDATE 的原子插入及排他锁。
    """
    model = key.class_
    ordered = sorted(rows, key=lambda row: str(row[key.key]))
    if session.get_bind().dialect.name == "mysql":
        await session.execute(
            mysql_insert(model).values(ordered).on_duplicate_key_update({key.key: key})
        )
        return
    locked = await session.scalars(
        select(key)
        .where(key.in_([row[key.key] for row in ordered]))
        .order_by(key)
        .with_hint(model, LockHints.UPSERT, "mssql")
    )
    existing = set(locked)
    missing = [row for row in ordered if row[key.key] not in existing]
    if missing:
        await session.execute(insert(model).values(missing))
