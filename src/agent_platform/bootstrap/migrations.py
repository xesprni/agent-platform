"""统一启动迁移。最新库仅查目录与连续回执，历史库在同一物理会话逐步升级。"""

from __future__ import annotations

from asyncmy.errors import Error as MySQLError
from sqlalchemy import DDL, MetaData, inspect, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from agent_platform.adapters.agent_runtime.sqlserver_models import StateBase
from agent_platform.bootstrap.backfill import Backfill
from agent_platform.bootstrap.database import Base, database_now
from agent_platform.bootstrap.db_errors import DatabaseErrors
from agent_platform.bootstrap.ddl import UPGRADES, Upgrade, sqlserver_metadata, upgrade_steps
from agent_platform.bootstrap.migration_lock import migration_lock
from agent_platform.bootstrap.migration_plan import (
    MigrationBase,
    MigrationRecord,
    Revision,
    revisions,
    sql_resources,
)
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import SchemaDefaults, SchemaError, check_schema
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaState


def _tables(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def _upgrade(connection: Connection, plan: Upgrade) -> None:
    """每步重新反射目标。MySQL DDL 隐式提交，断线重启时不可仅按版本重放整文件。"""
    prefix = "sqlserver/" if connection.dialect.name == "mssql" else ""
    script = sql_resources().joinpath(f"{prefix}upgrades/{plan.name}.sql").read_bytes()
    steps = tuple(upgrade_steps(plan, connection.dialect))
    # 每行均来自受信 ORM 导出，禁止换入手写 DML、事务控制或未登记的 DDL。
    if script != "".join(step.sql + ";\n" for step in steps).encode():
        raise SchemaError(f"打包 SQL 与 ORM 升级计划不一致：{plan.name}")
    for step in steps:
        inspector = inspect(connection)
        if not step.order:
            if any(item["name"] == step.name for item in inspector.get_columns(step.table)):
                continue
        else:
            indexes = {item["name"]: item for item in inspector.get_indexes(step.table)}
            existing = indexes.get(step.name)
            if existing:
                same = tuple(existing["column_names"]) == step.order and not existing["unique"]
                if step.drop and not same:
                    continue
                if not step.drop:
                    if not same:
                        raise SchemaError(f"存量索引定义不匹配：{step.name}")
                    continue
            elif step.drop:
                continue
        connection.execute(DDL(step.sql))


def _create_missing(connection: Connection, metadata: MetaData) -> None:
    """补齐空库建表中断留下的缺表和未建完的非唯一索引。不删表，不改写行。"""
    existing = _tables(connection)
    upgrades = {index for plan in UPGRADES for index in plan.indexes}
    for table in metadata.sorted_tables:
        if table.name not in existing:
            table.create(connection)
            continue
        if not table.indexes:
            continue
        present = {item["name"] for item in inspect(connection).get_indexes(table.name)}
        for index in table.indexes:
            if index.name not in present and str(index.name) not in upgrades:
                index.create(connection)


class SchemaMigrator:
    """持锁前、持锁后分别读取版本。失败不预记未完成的步骤，下一实例重新探测。"""

    def __init__(self, engine: AsyncEngine, wait_seconds: int) -> None:
        load_models()
        self.engine = engine
        self.wait_seconds = wait_seconds
        self.sqlserver = engine.dialect.name == "mssql"
        self.plan = revisions(self.sqlserver)
        self.sdk = SdkSchemaService(engine)
        self.required = set(Base.metadata.tables) | (
            set(StateBase.metadata.tables) if self.sqlserver else SchemaDefaults.SDK_TABLES
        )

    async def prepare(self, *, enabled: bool = True) -> None:
        """关闭自动迁移时只读校验，允许 DBA 直接安装无版本表的完整结构。"""
        stage = "检查版本"
        try:
            async with self.engine.connect() as connection:
                known = await connection.run_sync(_tables)
                completed = await self._completed(connection, known)
                if completed == len(self.plan):
                    return
                if not enabled:
                    if completed:
                        raise SchemaError("迁移尚未完成，自动迁移已关闭")
                    await connection.run_sync(check_schema)
            if not enabled:
                if (await self.sdk.inspect()).state != SdkSchemaState.READY:
                    raise SchemaError("持久化结构尚未就绪，自动迁移已关闭")
                return
            stage = "获取迁移锁"
            async with migration_lock(self.engine, self.wait_seconds) as connection:
                stage = "锁内检查版本"
                known = await connection.run_sync(_tables)
                completed = await self._completed(connection, known)
                if completed == len(self.plan):
                    return
                if known - self.required - {MigrationRecord.__tablename__}:
                    raise SchemaError("发现未知表，拒绝在非平台应用库执行迁移")
                if await connection.run_sync(lambda sync: inspect(sync).get_view_names()):
                    raise SchemaError("应用库含未知视图，拒绝迁移")
                if MigrationRecord.__tablename__ not in known:
                    stage = "创建迁移记录表"
                    await connection.run_sync(MigrationBase.metadata.create_all)
                await connection.commit()
                for revision in self.plan[completed:]:
                    stage = revision.name
                    await self._apply(connection, revision)
                    async with AsyncSession(connection) as session, session.begin():
                        session.add(
                            MigrationRecord(
                                version=revision.version,
                                name=revision.name,
                                checksum=revision.checksum,
                                engine=revision.engine,
                                executed_at=await database_now(session),
                            )
                        )
        except (SQLAlchemyError, MySQLError, OSError, TimeoutError) as error:
            code = DatabaseErrors.code(error)
            reason = (
                "数据库权限不足" if code in DatabaseErrors.PERMISSION else "连接或 SQL 执行失败"
            )
            raise SchemaError(f"数据库初始化失败（{stage}）：{reason}，错误号 {code}") from None

    async def _completed(self, connection: AsyncConnection, known: set[str]) -> int:
        if MigrationRecord.__tablename__ not in known:
            return 0
        fields = (
            MigrationRecord.version,
            MigrationRecord.name,
            MigrationRecord.checksum,
            MigrationRecord.engine,
        )
        rows = (
            await connection.execute(
                select(*fields).order_by(MigrationRecord.version).limit(len(self.plan) + 1)
            )
        ).all()
        if len(rows) > len(self.plan):
            raise SchemaError("数据库版本高于应用版本，禁止降级启动")
        for row, step in zip(rows, self.plan, strict=False):
            if tuple(row) != (step.version, step.name, step.checksum, step.engine):
                raise SchemaError(f"数据库迁移版本、引擎或校验和冲突：{step.name}")
        expected = self.required | {MigrationRecord.__tablename__}
        if len(rows) == len(self.plan) and known != expected:
            # 其他实例可能在本次目录读取与回执查询之间提交最后一步。
            if await connection.run_sync(_tables) != expected:
                raise SchemaError("迁移记录已完整但数据库表清单不一致")
        return len(rows)

    async def _apply(self, connection: AsyncConnection, revision: Revision) -> None:
        if revision.name == "baseline":
            metadata = sqlserver_metadata() if self.sqlserver else Base.metadata
            await connection.run_sync(_create_missing, metadata)
        elif revision.name == "perf_backfill":
            await connection.run_sync(check_schema)
            await connection.commit()
            await Backfill.apply(connection)
        elif revision.name == "agent_persistence":
            report = await self.sdk.initialize_on(connection)
            if report.state is not SdkSchemaState.READY:
                raise SchemaError(report.detail)
            await connection.commit()
            if not self.sqlserver:
                await connection.execution_options(isolation_level="READ COMMITTED")
        else:
            plan = next(item for item in UPGRADES if item.name == revision.name)
            await connection.run_sync(_upgrade, plan)
        await connection.commit()
