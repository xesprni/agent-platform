"""仅调度数据库用例的整笔事务重试；不可用于包含外部副作用的闭包。"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Final

from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database


class ScheduleTransactionRunner:
    """每次尝试重新开 Session，回滚成功退出后才退避，避免复用失败事务。"""

    RETRYABLE_MYSQL_CODES: Final[frozenset[int]] = frozenset({1205, 1213})

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database, self.settings = database, settings

    async def run[T](self, operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
        """执行仅含 ORM/确定计算的用例；取消、业务错误及非锁错误绝不自动重试。

        包括 commit 阶段的死锁/锁等待失败在内，整个事务重新执行。调用者不可在
        闭包外保留 ORM 实体，不可探测数据源、调用模型、发消息或改变外部状态。
        """
        for attempt in range(self.settings.schedule_transaction_attempts):
            try:
                async with self.database.sessions.begin() as session:
                    return await operation(session)
            except OperationalError as error:
                code = error.orig.args[0] if error.orig is not None and error.orig.args else None
                if (
                    not isinstance(code, int)
                    or code not in self.RETRYABLE_MYSQL_CODES
                    or attempt + 1 >= self.settings.schedule_transaction_attempts
                ):
                    raise
            await asyncio.sleep(self.settings.schedule_retry_backoff_seconds * (attempt + 1))
        raise RuntimeError("事务尝试次数配置无效")
