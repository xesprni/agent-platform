"""应用数据库连接池和事务基座；每个异步任务单独创建 Session。"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel, Field
from sqlalchemy import MetaData, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import QueuePool

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.engine import application_engine
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.references import ApplicationSession


class Base(DeclarativeBase):
    """业务模型基类；SDK 自有表不加入此 metadata。"""

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def new_id() -> str:
    """生成不依赖数据库轮询的资源标识。"""
    return str(uuid4())


def utcnow() -> datetime:
    """应用记录使用 UTC 无时区值，兼容 MySQL DATETIME(6)。"""
    return datetime.now(UTC).replace(tzinfo=None)


def aware(value: datetime) -> datetime:
    """将数据库 UTC 值恢复成执行上下文所需的明确时区。"""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def database_now(session: AsyncSession) -> datetime:
    """租约、截止时间一律使用数据库时钟，避免多 Worker 时钟偏差。"""
    return (await session.execute(select(func.utc_timestamp(6)))).scalar_one()


class DatabasePoolMetrics(BaseModel):
    """当前进程业务连接池的快照；capacity 包含允许的临时连接，无固定上限时留空。"""

    checked_out: int | None = Field(default=None, ge=0)
    idle: int | None = Field(default=None, ge=0)
    capacity: int | None = Field(default=None, ge=0)


class Database:
    """进程/事件循环生命周期内复用池；调用方负责关闭。"""

    def __init__(self, settings: Settings) -> None:
        # 某些维护入口只导入少数模块；完整登记才能发现其他模块指向待删父表的引用。
        self.agent_publisher: Callable[[str], Awaitable[None]] | None = None
        self.run_wakeup: Callable[[str, str], None] | None = None
        load_models()
        self.settings = settings
        self.engine = application_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            overflow=settings.db_max_overflow,
            statement_timeout=settings.database_statement_timeout_seconds,
        )
        self.sessions = async_sessionmaker(
            self.engine, expire_on_commit=False, sync_session_class=ApplicationSession
        )
        self._pool_capacity = (
            settings.db_pool_size + settings.db_max_overflow
            if settings.db_pool_size > 0 and settings.db_max_overflow >= 0
            else None
        )

    async def prepare(self, *, force: bool = False) -> None:
        """在报告就绪或开始接收任务前验证应用库。显式初始化命令可覆盖自动开关。"""
        from agent_platform.bootstrap.migrations import SchemaMigrator

        self.settings.validate_credentials()
        await SchemaMigrator(
            self.engine,
            self.settings.database_migration_lock_seconds,
            statement_timeout=self.settings.database_migration_statement_timeout_seconds,
        ).prepare(enabled=force or self.settings.database_auto_migrate)

    def wake_run(self, kind: str, run_id: str) -> None:
        """宿主可注入有界唤醒器。仅供已提交用例调用，维护进程仍由控制轮询派发。"""
        if self.run_wakeup is not None:
            self.run_wakeup(kind, run_id)

    def pool_metrics(self) -> DatabasePoolMetrics:
        """读取 SQLAlchemy 队列池当前已借出和已归还的连接数，无需向 MySQL 发起请求。"""
        pool = self.engine.pool
        if not isinstance(pool, QueuePool):
            return DatabasePoolMetrics()
        return DatabasePoolMetrics(
            checked_out=pool.checkedout(), idle=pool.checkedin(), capacity=self._pool_capacity
        )

    async def close(self) -> None:
        """在所属循环退出前释放池。"""
        await self.engine.dispose()
