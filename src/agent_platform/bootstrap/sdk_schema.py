"""检查和显式初始化同一应用库中的 LangGraph 表。MySQL 沿用 SDK 自有迁移，SQL Server 由持久化适配器建表。

首次设置、部署 CLI 和已有安装的组件页共享此服务。检查只读目录、版本回执和随机
探测键。初始化在同一 MySQL 物理连接上持有命名锁并执行官方 setup，连接断开时
MySQL 同时收回锁。已落库的 DDL 无法整体回滚，账本不明时保留现场供人工核对。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
from typing import Final
from uuid import uuid4

from asyncmy import Connection
from asyncmy.errors import Error as MySQLError
from langgraph.checkpoint.mysql.asyncmy import AsyncMySaver
from langgraph.store.base import GetOp
from langgraph.store.mysql.asyncmy import AsyncMyStore
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import DDL, Integer, String, column, false, func, inspect, select, table
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from agent_platform.adapters.agent_runtime.sqlserver_models import StateBase
from agent_platform.adapters.agent_runtime.store_json import deserialize_store_value
from agent_platform.bootstrap.config import DEFAULT_MIGRATION_STATEMENT_SECONDS
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.migration_lock import (
    MigrationLockBusyError,
    MigrationLockLostError,
    migration_lock,
)
from agent_platform.bootstrap.schema import SchemaDefaults, SchemaError
from agent_platform.shared.contracts import DomainError


class SdkSchemaState(StrEnum):
    """只读检查结果；仅缺少完整组件时允许由服务自动补齐。"""

    READY = "ready"
    INITIALIZING = "starting"
    NEEDS_INITIALIZATION = "needs_initialization"
    INCONSISTENT = "inconsistent"
    UNAVAILABLE = "unavailable"


class SdkStorageMetrics(BaseModel):
    """本次只读核验的目录和探针结果。不可达或尚未检查的读数保留为空。"""

    present_tables: int | None = Field(default=None, ge=0)
    required_tables: int = Field(default=len(SchemaDefaults.SDK_TABLES), ge=0)
    checkpoint_readable: bool | None = None
    store_readable: bool | None = None


@dataclass(frozen=True)
class SdkSchemaReport:
    """状态与可公开的诊断；缺表清单仅含固定版本的 SDK 表名。"""

    state: SdkSchemaState
    detail: str
    missing_tables: tuple[str, ...] = ()
    metrics: SdkStorageMetrics = field(default_factory=SdkStorageMetrics)


class SdkSchemaSettings(BaseSettings):
    """检查、争锁及整个初始化的时间预算，单位均为秒。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_SDK_SCHEMA_", extra="ignore")
    inspect_timeout_seconds: float = Field(default=5, gt=0, le=60)
    lock_wait_seconds: int = Field(default=30, ge=0, le=120)
    initialize_timeout_seconds: float = Field(default=120, gt=0, le=600)


@dataclass(frozen=True)
class _SdkComponent:
    """表名与回执对应关系固定于当前适配器，最终版本从锁定 SDK 取得。"""

    ledger: str
    tables: frozenset[str]
    adapter: type[AsyncMySaver] | type[AsyncMyStore]

    @property
    def steps(self) -> int:
        """从锁定 SDK 的迁移列表取得预期版本数量。"""
        return len(self.adapter.MIGRATIONS)

    def conflict(self, present: set[str], versions: tuple[int, ...]) -> str | None:
        """只信任完整连续的回执；DDL 与写回执间断开时不能自动重放。"""
        if self.ledger not in present and not self.tables.isdisjoint(present):
            return f"已有 SDK 状态表，但缺少 {self.ledger} 迁移记录表"
        if versions == tuple(range(self.steps)):
            if not self.tables.issubset(present):
                return f"{self.ledger} 已记录全部迁移，但对应状态表缺失"
        elif versions or not self.tables.isdisjoint(present):
            return f"{self.ledger} 与当前 SDK 迁移不一致（已读取 {len(versions)} 条，预期 {self.steps} 条）"
        return None


class SdkSchemaService:
    """针对应用配置的唯一写库 检查与初始化；输入中不接受库名或连接信息。"""

    _BLOB_TABLE: Final = "checkpoint_blobs"
    _COMPONENTS: Final = (
        _SdkComponent(
            "checkpoint_migrations",
            frozenset(("checkpoints", _BLOB_TABLE, "checkpoint_writes")),
            AsyncMySaver,
        ),
        _SdkComponent("store_migrations", frozenset(("store",)), AsyncMyStore),
    )
    # SDK 的 JSON_TABLE 声明了 utf8mb4。对本次新建的列使用相同声明，
    # 让 MySQL 在当前实例上为物理列和虚拟列选择同一排序规则。
    _ALIGN_NEW_CHANNEL: Final = DDL(
        "ALTER TABLE checkpoint_blobs "
        "MODIFY COLUMN channel VARCHAR(150) CHARACTER SET utf8mb4 NOT NULL "
        "DEFAULT '' COMMENT '检查点数据通道名称'"
    )
    _COLLATION_CONFLICT: Final = 1267
    _STRUCTURE_ERRORS: Final = frozenset((1054, 1146, _COLLATION_CONFLICT))
    _CATALOG: Final = table(
        "TABLES",
        column("TABLE_SCHEMA", String),
        column("TABLE_NAME", String),
        column("TABLE_TYPE", String),
        schema="information_schema",
    )

    def __init__(
        self,
        engine: AsyncEngine,
        settings: SdkSchemaSettings | None = None,
        *,
        statement_timeout: int = DEFAULT_MIGRATION_STATEMENT_SECONDS,
    ) -> None:
        self.statement_timeout = statement_timeout
        self.engine = engine
        self.settings = settings or SdkSchemaSettings()
        # MySQL 命名锁对整个实例可见且限长 64；同库的 CLI、不同 Pod 共用同一名称。
        database = engine.url.database
        if not database:
            raise ValueError("SDK 初始化需要明确的应用数据库")
        self._lock_name = "ap-sdk-" + sha256(database.casefold().encode()).hexdigest()[:48]

    async def inspect(self) -> SdkSchemaReport:
        """在有界时间内读取目录、SDK 记录与探测键，不运行 setup 或读取真实对话。"""
        metrics = SdkStorageMetrics()
        try:
            async with (
                asyncio.timeout(self.settings.inspect_timeout_seconds),
                self._connection() as connection,
            ):
                if connection.dialect.name == "mssql":
                    return await self._sqlserver_report(connection, metrics)
                report = await self._report(connection, metrics)
                # SDK 的 DDL 每步独立提交；运行中的迁移会短暂出现不完整的表和回执。
                if (
                    report.state is not SdkSchemaState.READY
                    and await connection.scalar(select(func.is_used_lock(self._lock_name)))
                    is not None
                ):
                    return SdkSchemaReport(
                        SdkSchemaState.INITIALIZING, "当前数据库正在初始化 SDK。", metrics=metrics
                    )
                return report
        except (SQLAlchemyError, SchemaError, MySQLError, OSError, TimeoutError) as error:
            return replace(self._error_report(error), metrics=metrics)

    async def initialize(self) -> SdkSchemaReport:
        """在锁内重查；仅为缺少的组件执行 SDK setup，成功后再验证读取。

        完整库重复操作不执行 DDL。争锁超时、迁移不一致、权限或连接故障分别返回
        可公开的 DomainError。异常或取消时销毁当前物理连接，避免命名锁留在池中。
        """
        try:
            budget = asyncio.timeout(self.settings.initialize_timeout_seconds)
            target = (
                migration_lock(
                    self.engine,
                    self.settings.lock_wait_seconds,
                    deadline=budget.when(),
                    statement_timeout=self.statement_timeout,
                )
                if self.engine.dialect.name == "mssql"
                else self._connection()
            )
            async with budget, target as connection:
                return await self.initialize_on(connection)
        except (SQLAlchemyError, SchemaError, MySQLError, OSError, TimeoutError) as error:
            report = self._error_report(error)
            if report.state is SdkSchemaState.INITIALIZING:
                raise DomainError("SDK_INITIALIZATION_BUSY", report.detail, 409) from None
            if report.state is SdkSchemaState.INCONSISTENT:
                raise DomainError("SDK_SCHEMA_INCONSISTENT", report.detail, 409) from None
            raise DomainError(
                "SDK_INITIALIZATION_FAILED", f"{report.detail} 请刷新并核对迁移记录。", 503
            ) from None

    async def initialize_on(self, connection: AsyncConnection) -> SdkSchemaReport:
        """调用者持有迁移锁或独占连接；异常必须使连接失效，避免 SDK 命名锁入池。"""
        if connection.dialect.name == "mssql":
            from agent_platform.bootstrap.ddl import check_sqlserver

            async with connection.begin():
                await connection.run_sync(StateBase.metadata.create_all)
                await connection.run_sync(check_sqlserver, StateBase.metadata)
                return await self._sqlserver_report(connection, SdkStorageMetrics())
        try:
            return await self._initialize_mysql(connection)
        except BaseException:
            await connection.invalidate()
            raise

    async def _sqlserver_report(
        self, connection: AsyncConnection, metrics: SdkStorageMetrics
    ) -> SdkSchemaReport:
        """仅做目录和无结果的完整列读取，防止探针读取真实对话内容。"""
        metrics.required_tables = len(StateBase.metadata.tables)
        present = await connection.run_sync(lambda sync: set(inspect(sync).get_table_names()))
        missing = tuple(sorted(set(StateBase.metadata.tables) - present))
        metrics.present_tables = metrics.required_tables - len(missing)
        if missing:
            return SdkSchemaReport(
                SdkSchemaState.NEEDS_INITIALIZATION, "缺少 SQL Server 持久化表", missing, metrics
            )
        for item in StateBase.metadata.sorted_tables:
            await connection.execute(select(item).where(false()))
        metrics.checkpoint_readable = metrics.store_readable = True
        return SdkSchemaReport(SdkSchemaState.READY, "SQL Server 持久化读取通过", metrics=metrics)

    async def _initialize_mysql(self, connection: AsyncConnection) -> SdkSchemaReport:
        # SDK 按步骤提交 DDL 和版本回执，其原生驱动必须处于 autocommit。
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = await connection.scalar(
            select(func.get_lock(self._lock_name, self.settings.lock_wait_seconds))
        )
        if acquired == 0:
            raise DomainError(
                "SDK_INITIALIZATION_BUSY",
                "其他实例正在初始化 SDK，请稍后刷新。",
                409,
            )
        if acquired != 1:
            raise DomainError(
                "SDK_INITIALIZATION_FAILED",
                "无法取得 SDK 初始化锁，请核对数据库连接。",
                503,
            )
        report = await self._initialize_locked(connection)
        released = await connection.scalar(select(func.release_lock(self._lock_name)))
        if released != 1:
            raise DomainError(
                "SDK_INITIALIZATION_FAILED",
                "初始化锁状态异常，请重新检查组件状态。",
                503,
            )
        return report

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        """取消、争锁异常或 SDK 原生 I/O 中断时销毁物理连接，避免脏协议和遗留命名锁。"""
        async with self.engine.connect() as connection:
            try:
                yield connection
            except BaseException:
                await connection.invalidate()
                raise

    async def _initialize_locked(self, connection: AsyncConnection) -> SdkSchemaReport:
        report = await self._report(connection, SdkStorageMetrics())
        if report.state is SdkSchemaState.INCONSISTENT:
            raise DomainError("SDK_SCHEMA_INCONSISTENT", report.detail, 409)
        if report.state is SdkSchemaState.READY:
            return report
        driver = await self._driver(connection)
        for component in self._COMPONENTS:
            missing = component.tables.intersection(report.missing_tables)
            if not missing:
                continue
            await component.adapter(driver).setup()
            if self._BLOB_TABLE in missing:
                # 同库锁内仅调整刚创建的空表；已有数据的主键变更由 DBA 手动执行。
                await connection.execute(self._ALIGN_NEW_CHANNEL)
        result = await self._report(connection, SdkStorageMetrics())
        if result.state is not SdkSchemaState.READY:
            raise DomainError("SDK_SCHEMA_INCONSISTENT", result.detail, 409)
        return result

    async def _report(
        self, connection: AsyncConnection, metrics: SdkStorageMetrics
    ) -> SdkSchemaReport:
        """复用六张表的目录与 SDK 实读探针，逐步记录已确认结果，发生超时仍可报告前序读数。"""
        catalog = self._CATALOG.c
        rows = await connection.execute(
            select(catalog.TABLE_NAME, catalog.TABLE_TYPE).where(
                catalog.TABLE_SCHEMA == func.database(),
                catalog.TABLE_NAME.in_(SchemaDefaults.SDK_TABLES),
            )
        )
        objects = dict(rows.tuples().all())
        present = set(objects)
        missing = tuple(sorted(SchemaDefaults.SDK_TABLES - present))
        metrics.present_tables = sum(kind == "BASE TABLE" for kind in objects.values())
        if "checkpoints" not in present:
            metrics.checkpoint_readable = False
        if "store" not in present:
            metrics.store_readable = False
        if any(kind != "BASE TABLE" for kind in objects.values()):
            return SdkSchemaReport(
                SdkSchemaState.INCONSISTENT,
                "SDK 表名被其他类型对象占用，请核对数据库结构。",
                missing,
                metrics,
            )
        for component in self._COMPONENTS:
            versions: tuple[int, ...] = ()
            if component.ledger in present:
                ledger = table(component.ledger, column("v", Integer))
                versions = tuple(
                    await connection.scalars(
                        select(ledger.c.v).order_by(ledger.c.v).limit(component.steps + 1)
                    )
                )
            conflict = component.conflict(present, versions)
            if conflict:
                return SdkSchemaReport(
                    SdkSchemaState.INCONSISTENT, conflict + "，请核对后处理。", missing, metrics
                )
        driver = await self._driver(connection)
        probe_id = str(uuid4())
        if "checkpoints" in present:
            try:
                await AsyncMySaver(driver).aget_tuple({"configurable": {"thread_id": probe_id}})
            except MySQLError as error:
                if self._confirms_read_failure(error):
                    metrics.checkpoint_readable = False
                raise
            metrics.checkpoint_readable = True
        if "store" in present:
            try:
                store = AsyncMyStore(driver, deserializer=deserialize_store_value)
                await store.abatch([GetOp(("sdk_schema_probe",), probe_id)])
            except MySQLError as error:
                if self._confirms_read_failure(error):
                    metrics.store_readable = False
                raise
            metrics.store_readable = True
        if missing:
            return SdkSchemaReport(
                SdkSchemaState.NEEDS_INITIALIZATION, "缺少 SDK 表，可单独初始化。", missing, metrics
            )
        return SdkSchemaReport(
            SdkSchemaState.READY, "Checkpoint 与 Store 的迁移记录和读取检查通过。", metrics=metrics
        )

    @classmethod
    def _confirms_read_failure(cls, error: MySQLError) -> bool:
        """结构或权限错误可以确认读取失败；断连和超时只说明未取得读数。"""
        errno = DatabaseErrors.code(error)
        return errno in cls._STRUCTURE_ERRORS or errno in DatabaseErrors.PERMISSION

    @staticmethod
    async def _driver(connection: AsyncConnection) -> Connection:
        """SDK 的公开构造器接收已持锁的同一 asyncmy 连接；原生 SQL 始终由 SDK 执行。"""
        raw = await connection.get_raw_connection()
        if not isinstance(raw.driver_connection, Connection):
            raise TypeError("SDK 表检查需要 asyncmy 驱动")
        return raw.driver_connection

    @classmethod
    def _error_report(cls, error: Exception) -> SdkSchemaReport:
        """只公开数字错误码与分类，不带 SQL、主机、账号或底层异常详情。"""
        errno = DatabaseErrors.code(error)
        vendor = "SQL Server" if DatabaseErrors.sqlstate(error) else "MySQL"
        if isinstance(error, MigrationLockBusyError):
            return SdkSchemaReport(
                SdkSchemaState.INITIALIZING, "其他实例正在初始化 SDK，请稍后刷新。"
            )
        if isinstance(error, MigrationLockLostError):
            return SdkSchemaReport(SdkSchemaState.UNAVAILABLE, "SDK 初始化锁的连接或状态异常。")
        if isinstance(error, SchemaError):
            return SdkSchemaReport(
                SdkSchemaState.INCONSISTENT, "SDK 结构检查失败，请核对版本和表结构。"
            )
        if errno == cls._COLLATION_CONFLICT:
            return SdkSchemaReport(
                SdkSchemaState.INCONSISTENT,
                "SDK 读取时排序规则冲突（MySQL 1267）。请核对 checkpoint_blobs.channel 与当前数据库默认 utf8mb4 排序规则一致。",
            )
        if errno in cls._STRUCTURE_ERRORS or errno in (207, 208):
            return SdkSchemaReport(
                SdkSchemaState.INCONSISTENT, f"SDK 读取发现表结构不匹配（{vendor} {errno}）。"
            )
        if errno in DatabaseErrors.PERMISSION:
            return SdkSchemaReport(
                SdkSchemaState.UNAVAILABLE, f"数据库账号权限不足（{vendor} {errno}）。"
            )
        code = f"（{vendor} {errno}）" if errno is not None else ""
        return SdkSchemaReport(SdkSchemaState.UNAVAILABLE, f"数据库操作超时或失败{code}。")
