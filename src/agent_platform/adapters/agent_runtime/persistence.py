"""按应用库方言装配 Saver/Store，独立连接预算，资源仅在所属事件循环使用。"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Final, cast

import asyncmy
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.mysql._ainternal import AsyncPool
from langgraph.store.base import BaseStore
from langgraph.store.mysql.asyncmy import AsyncMyStore
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from agent_platform.adapters.agent_runtime.checkpoint_metrics import ObservedAsyncMySaver
from agent_platform.adapters.agent_runtime.store_json import deserialize_store_value
from agent_platform.bootstrap.config import DEFAULT_MIGRATION_STATEMENT_SECONDS, Settings
from agent_platform.bootstrap.engine import DatabaseEngine, application_engine
from agent_platform.bootstrap.sdk_schema import SdkSchemaService
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.observability.registry import NullMetrics


@dataclass(frozen=True, kw_only=True)
class PersistenceOptions:
    """仅由部署配置创建；MySQL 两池分别限额，SQL Server 共用一个有界状态池。"""

    database_url: str = field(repr=False)
    statement_timeout_seconds: int = 30
    initialization_statement_timeout_seconds: int = DEFAULT_MIGRATION_STATEMENT_SECONDS
    max_connections: int = 2
    connect_timeout_seconds: int = 5
    recycle_seconds: int = 900

    @classmethod
    def from_settings(cls, settings: Settings) -> PersistenceOptions:
        """SQL Server 共用状态池默认四连接，匹配原 MySQL 两个各两连接池的总预算。"""
        return cls(
            database_url=settings.database_url,
            statement_timeout_seconds=settings.state_statement_timeout_seconds,
            initialization_statement_timeout_seconds=settings.database_migration_statement_timeout_seconds,
            max_connections=settings.state_pool_size
            if settings.database_engine is DatabaseEngine.SQLSERVER
            else 2,
        )


@dataclass(frozen=True, kw_only=True)
class PurgeAgentStateCommand:
    """仅服务端从冻结会话构造；一个批次的 SDK key 数量有上限。"""

    checkpoint_ids: tuple[str, ...]
    memory_namespace: tuple[str, str, str, str]
    memory_keys: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            self.memory_namespace[0] != "agent_memory"
            or len(self.checkpoint_ids) + len(self.memory_keys)
            > AgentPersistenceFactory.PURGE_MAX_TARGETS
        ):
            raise ValueError("SDK 清理命名空间或批大小无效")


class AgentPersistenceFactory:
    """为一个进程和事件循环持有 Saver/Store；不能跨 fork 或循环复用。"""

    PURGE_MAX_TARGETS: Final = 100

    def __init__(
        self, options: PersistenceOptions, *, metrics: MetricsRecorder | None = None
    ) -> None:
        self.options = options
        self.metrics = metrics if metrics is not None else NullMetrics()
        self._pools: list[asyncmy.Pool] = []
        self._owner: tuple[int, int] | None = None
        self._state_engine: AsyncEngine | None = None
        self.checkpointer: BaseCheckpointSaver | None = None
        self.store: BaseStore | None = None

    async def open(self) -> AgentPersistenceFactory:
        """连接已迁移的数据库，不在请求或 Worker 启动时隐式建表。"""
        owner = (os.getpid(), id(asyncio.get_running_loop()))
        if self._owner is not None:
            if self._owner != owner:
                raise RuntimeError("Agent 持久池不能跨进程或事件循环复用")
            return self
        url = make_url(self.options.database_url)
        try:
            if url.get_backend_name() == "mssql":
                from agent_platform.adapters.agent_runtime.sqlserver_saver import SqlServerSaver
                from agent_platform.adapters.agent_runtime.sqlserver_store import SqlServerStore

                self._state_engine = application_engine(
                    url,
                    pool_size=self.options.max_connections,
                    overflow=0,
                    recycle=self.options.recycle_seconds,
                    timeout=self.options.connect_timeout_seconds,
                    statement_timeout=self.options.statement_timeout_seconds,
                )
                sessions = async_sessionmaker(self._state_engine, expire_on_commit=False)
                self.checkpointer = SqlServerSaver(sessions, metrics=self.metrics)
                self.store = SqlServerStore(sessions)
                self._owner = owner
                return self
            # Checkpointer 与 Store 各自独占一个 SDK 池；只装配连接，不执行平台业务 SQL。
            for _role in ("checkpointer", "store"):
                self._pools.append(
                    await asyncmy.create_pool(
                        host=url.host or "127.0.0.1",
                        port=url.port or 3306,
                        user=url.username,
                        password=url.password,
                        db=url.database,
                        minsize=1,
                        maxsize=self.options.max_connections,
                        autocommit=True,
                        charset="utf8mb4",
                        connect_timeout=self.options.connect_timeout_seconds,
                        pool_recycle=self.options.recycle_seconds,
                        init_command="SET time_zone = '+00:00'",
                    )
                )
            # mysql-checkpoint 3.0 的 AsyncPool.acquire 注解遗漏异步上下文管理器。
            # 锁定版本源码实际使用 async with acquire()；只在此 SDK 边界修正类型，
            # test_agent_persistence 以真实 MySQL 验证其运行协议，业务层仍保持强类型。
            self.checkpointer = ObservedAsyncMySaver(
                cast(AsyncPool[asyncmy.Connection], self._pools[0]), metrics=self.metrics
            )
            self.store = AsyncMyStore(
                cast(AsyncPool[asyncmy.Connection], self._pools[1]),
                deserializer=deserialize_store_value,
            )
            self._owner = owner
        except BaseException:
            await self.close()
            raise
        return self

    async def purge_thread_state(self, command: PurgeAgentStateCommand) -> None:
        """通过 SDK 公共删除能力清理整组状态；可重试，不复制内部 SQL。

        调用方必须已冻结会话并确认无写入者。SDK 和平台 ORM 非同一事务，
        任一步骤失败均保留平台清理清单；部分删除后重试安全且不会重建状态。
        """
        if self.checkpointer is None or self.store is None:
            raise RuntimeError("Agent 持久池未打开")
        for checkpoint_id in sorted(set(command.checkpoint_ids)):
            await self.checkpointer.adelete_thread(checkpoint_id)
        for key in sorted(set(command.memory_keys)):
            await self.store.adelete(command.memory_namespace, key)
            await self.store.adelete((*command.memory_namespace, "v4"), key)

    async def setup(self) -> None:
        """显式初始化使用与部署入口相同的同库锁、列定义和读探针，然后打开运行时池。"""
        if make_url(self.options.database_url).get_backend_name() == "mssql":
            await self.open()
            if self._state_engine is None:
                raise RuntimeError("持久化连接池未打开")
            try:
                await SdkSchemaService(
                    self._state_engine,
                    statement_timeout=self.options.initialization_statement_timeout_seconds,
                ).initialize()
            except BaseException:
                await self.close()
                raise
            return
        engine = create_async_engine(
            make_url(self.options.database_url).set(drivername="mysql+asyncmy"),
            poolclass=NullPool,
            connect_args={"connect_timeout": self.options.connect_timeout_seconds},
            hide_parameters=True,
        )
        try:
            await SdkSchemaService(engine).initialize()
        finally:
            await engine.dispose()
        await self.open()

    async def close(self) -> None:
        """释放状态池；调用方须先停止使用它们的图执行。"""
        for pool in self._pools:
            pool.close()
        for pool in self._pools:
            await pool.wait_closed()
        if self._state_engine is not None:
            await self._state_engine.dispose()
            self._state_engine = None
        self._pools.clear()
        self.checkpointer = None
        self.store = None
        self._owner = None

    async def __aenter__(self) -> AgentPersistenceFactory:
        return await self.open()

    async def __aexit__(self, *_: object) -> None:
        await self.close()
