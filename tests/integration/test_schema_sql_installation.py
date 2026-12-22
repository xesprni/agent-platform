"""在显式隔离空库验证当前单库 SQL 安装，保留安装证据，不清理共享数据库。"""

# ruff: noqa: E402
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.mysql.asyncmy import AsyncMySaver
from langgraph.store.mysql.asyncmy import AsyncMyStore
from sqlalchemy import MetaData, Table, column, func, inspect, select, table
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.adapters.delivery.target_model import PolicyResult
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Base, Database, new_id, utcnow
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import (
    SchemaError,
    check_schema,
    create_schema,
    explicit_url,
    table_signature,
)
from agent_platform.bootstrap.sdk_schema import SdkSchemaService, SdkSchemaState
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import LoginCommand
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.schedules.models import Schedule
from agent_platform.shared.contracts import DomainError
from tools.schema_export import artifacts
from tools.schema_export_mysql import MysqlClient, MysqlClientOptions

pytestmark = pytest.mark.integration


async def table_names(url: URL) -> set[str]:
    """只读检查明确目标目录，及时释放连接。"""
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(lambda sync: set(inspect(sync).get_table_names()))
    finally:
        await engine.dispose()


def initialize_import(url: URL) -> None:
    """调用实际管理员/SDK 部署入口，不打印可能含秘密的子进程输出。"""
    process = subprocess.run(
        [sys.executable, "-m", "agent_platform.bootstrap.initialize"],
        env={**os.environ, "AGENT_PLATFORM_DATABASE_URL": url.render_as_string(hide_password=False)},
        capture_output=True,
        timeout=120,
        cwd=ROOT,
    )
    assert process.returncode == 0, "SDK/管理员初始化失败；原始输出未打印以保护配置"


async def test_sql_installation_schema_and_reentrant_initialization() -> None:
    if os.environ.get("AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST") != "1" or not os.environ.get(
        "AGENT_PLATFORM_SQL_IMPORT_URL"
    ):
        pytest.skip("一次性安装需要 AGENT_PLATFORM_RUN_SQL_INSTALLATION_TEST=1 和显式空 AGENT_PLATFORM_SQL_IMPORT_URL")
    target = explicit_url("AGENT_PLATFORM_SQL_IMPORT_URL")
    assert not await table_names(target), "导入目标必须为空；不会删除已有数据"
    load_models()
    generated = artifacts(Base.metadata)
    assert (ROOT / "sql/schema.sql").read_bytes() == generated["schema.sql"]
    client = MysqlClient(
        MysqlClientOptions(url=target, container=os.environ.get("AGENT_PLATFORM_SQL_MYSQL_CONTAINER"))
    )
    await asyncio.to_thread(client.import_script, generated["schema.sql"])
    assert await table_names(target) == set(Base.metadata.tables)
    settings = Settings(database_url=target.render_as_string(hide_password=False))
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            await connection.run_sync(check_schema)
            with pytest.raises(SchemaError, match="空库"):
                await connection.run_sync(create_schema)
        await asyncio.to_thread(initialize_import, target)
        sdk_tables = await table_names(target) - set(Base.metadata.tables)
        assert sdk_tables
        async with database.sessions() as session:
            first = await session.scalar(select(Identity))
            assert first is not None and first.password_hash
            first_state = (first.id, first.uid, first.password_hash)
            event_id = new_id()
            session.add(
                PolicyResult(
                    tenant_id="sql-install-test",
                    event_id=event_id,
                    run_id=new_id(),
                    policy_id=None,
                    policy_version=None,
                    request_id=event_id,
                    execution_status="SUCCEEDED",
                    payload={"evidence": "retained"},
                    payload_digest="fixed",
                    completed_at=utcnow(),
                )
            )
            await session.commit()
        await asyncio.to_thread(initialize_import, target)
        assert await table_names(target) - set(Base.metadata.tables) == sdk_tables
        async with database.engine.connect() as connection:
            await connection.run_sync(check_schema)
            with pytest.raises(SchemaError, match="空库"):
                await connection.run_sync(create_schema)
        async with database.sessions() as session:
            assert await session.scalar(select(func.count()).select_from(Identity)) == 1
            second = await session.scalar(select(Identity))
            assert (
                second is not None and (second.id, second.uid, second.password_hash) == first_state
            )
            result_row = await session.scalar(
                select(PolicyResult).where(PolicyResult.event_id == event_id)
            )
            assert result_row is not None and result_row.payload == {"evidence": "retained"}
            assert settings.bootstrap_password is not None
            result = await IdentityService(session, settings).login(
                LoginCommand(
                    tenant_id=settings.bootstrap_tenant_id,
                    username=settings.bootstrap_username,
                    password=settings.bootstrap_password.get_secret_value(),
                )
            )
            assert result["token_type"] == "bearer"
    finally:
        await database.close()


async def test_orm_empty_database_creation() -> None:
    if not os.environ.get("AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL"):
        pytest.skip("ORM 建表需另一个显式空 AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL")
    target = explicit_url("AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL")
    engine = create_async_engine(target, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(create_schema)
            await connection.run_sync(check_schema)
        assert await table_names(target) == set(Base.metadata.tables)
    finally:
        await engine.dispose()


async def upgrade_existing_branch_tables(engine: AsyncEngine, client: MysqlClient) -> None:
    """仅在已验空的测试库构造有历史行的旧表，整份执行 DBA 脚本并与当前 ORM 对照。"""
    platform_tables = [Base.metadata.tables[name] for name in ("schedule", "identity")]
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=platform_tables)
    sessions = async_sessionmaker(engine)
    scheduled_at = utcnow()
    account_uid = new_id()
    async with sessions.begin() as session:
        session.add(
            Identity(
                id=1,
                uid=account_uid,
                tenant_id="qa",
                username="原账号",
                permissions=["read"],
                password_hash="synthetic-upgrade-digest",
                revision=7,
            )
        )
        session.add(
            Schedule(
                id=1,
                tenant_id="qa",
                name="原计划",
                definition={"retained": True},
                service_identity_id=1,
                next_run_at=scheduled_at,
                effective_at=scheduled_at,
            )
        )
    async with sessions() as session:
        account = await session.get(Identity, 1)
        assert (
            account is not None and account.username == "原账号" and account.permissions == ["read"]
        )
        assert account.uid == account_uid and account.password_hash == "synthetic-upgrade-digest"
        assert account.revision == 7
        await session.refresh(account, attribute_names=["theme_preferences", "theme_revision"])
        assert account.theme_preferences is None and account.theme_revision == 0
        assert account.auth_failure_window_start is None and account.auth_failure_count == 0
        schedule = await session.get(Schedule, 1)
        assert (
            schedule is not None
            and schedule.name == "原计划"
            and schedule.definition == {"retained": True}
        )
        assert schedule.creation_key_digest is None and schedule.creation_input_digest is None


@pytest.mark.parametrize(
    "target_variable",
    ["AGENT_PLATFORM_SDK_MANUAL_INSTALL_URL", "AGENT_PLATFORM_SDK_MANUAL_REPAIR_URL", "AGENT_PLATFORM_SDK_AUTO_INSTALL_URL"],
)
async def test_checkpoint_channel_collation_and_retained_data(target_variable: str) -> None:
    """三个显式空库均使用 utf8mb4_unicode_ci，覆盖初装、存量修复及 SDK 自动初始化。"""
    if not os.environ.get(target_variable):
        pytest.skip(f"需要独占的 utf8mb4_unicode_ci 空库 {target_variable}")
    target = explicit_url(target_variable)
    assert not await table_names(target), "目标必须为空，保留既有测试库及业务数据"
    client = MysqlClient(
        MysqlClientOptions(url=target, container=os.environ.get("AGENT_PLATFORM_SQL_MYSQL_CONTAINER"))
    )
    engine = create_async_engine(target, hide_parameters=True)
    service = SdkSchemaService(engine)
    uri = target.render_as_string(hide_password=False)
    try:
        schemas = table(
            "SCHEMATA",
            column("SCHEMA_NAME"),
            column("DEFAULT_COLLATION_NAME"),
            schema="information_schema",
        )
        async with engine.connect() as connection:
            collation = await connection.scalar(
                select(schemas.c.DEFAULT_COLLATION_NAME).where(
                    schemas.c.SCHEMA_NAME == func.database()
                )
            )
            assert collation == "utf8mb4_unicode_ci", "目标库须复现原来的列继承条件"
        async with (
            AsyncMySaver.from_conn_string(uri) as saver,
            AsyncMyStore.from_conn_string(uri) as store,
        ):
            if target_variable == "AGENT_PLATFORM_SDK_MANUAL_INSTALL_URL":
                await asyncio.to_thread(
                    client.import_script,
                    (ROOT / "sql/initialize_agent_persistence.sql").read_bytes(),
                )
            elif target_variable == "AGENT_PLATFORM_SDK_AUTO_INSTALL_URL":
                factory = AgentPersistenceFactory(PersistenceOptions(database_url=uri))
                try:
                    await factory.setup()
                finally:
                    await factory.close()
            else:
                # 原版 SDK 创建的 channel 继承库默认排序规则，构成已部署旧结构。
                await saver.setup()
                await store.setup()
            checkpoint = empty_checkpoint()
            checkpoint["channel_versions"] = {"messages": "1"}
            checkpoint["channel_values"] = {"messages": ["保留历史对话"]}
            config = await saver.aput(
                {"configurable": {"thread_id": "probe", "checkpoint_ns": ""}},
                checkpoint,
                {},
                checkpoint["channel_versions"],
            )
            await saver.aput_writes(config, [("messages", "待处理消息")], "task")
            await store.aput(("probe",), "history", {"retained": True})
            if target_variable == "AGENT_PLATFORM_SDK_MANUAL_REPAIR_URL":
                report = await service.inspect()
                assert report.state is SdkSchemaState.INCONSISTENT
                assert report.metrics.present_tables == report.metrics.required_tables
                assert "1267" in report.detail
                with pytest.raises(DomainError) as rejected:
                    await service.initialize()
                assert rejected.value.code == "SDK_SCHEMA_INCONSISTENT"
                await upgrade_existing_branch_tables(engine, client)
            if target_variable == "AGENT_PLATFORM_SDK_AUTO_INSTALL_URL":
                assert (await service.initialize()).state is SdkSchemaState.READY
            # MySQL 将无默认值报告为 NULL；审核要求的是显式的空字符串和列注释。
            columns = table(
                "COLUMNS",
                column("TABLE_SCHEMA"),
                column("TABLE_NAME"),
                column("COLUMN_NAME"),
                column("COLUMN_DEFAULT"),
                column("COLUMN_COMMENT"),
                schema="information_schema",
            ).c
            async with engine.connect() as connection:
                attributes = await connection.execute(
                    select(columns.COLUMN_DEFAULT, columns.COLUMN_COMMENT).where(
                        columns.TABLE_SCHEMA == func.database(),
                        columns.TABLE_NAME == "checkpoint_blobs",
                        columns.COLUMN_NAME == "channel",
                    )
                )
                assert attributes.one() == ("", "检查点数据通道名称")
            report = await service.inspect()
            assert report.state is SdkSchemaState.READY, report.detail
            assert report.metrics.checkpoint_readable and report.metrics.store_readable
            restored = await saver.aget_tuple(config)
            assert restored is not None and restored.checkpoint == checkpoint
            assert restored.pending_writes == [("task", "messages", "待处理消息")]
            item = await store.aget(("probe",), "history")
            assert item is not None and item.value == {"retained": True}
    finally:
        await engine.dispose()


async def test_synthetic_backup_child_first_timestamp_and_escaped_data(tmp_path: Path) -> None:
    """仅恢复两张合成表，真实验证原顺序、UTC TIMESTAMP与反斜线语义；不执行历史DML。"""
    if not os.environ.get("AGENT_PLATFORM_SQL_BACKUP_RESTORE_TEST_URL"):
        pytest.skip("合成恢复需显式独立空AGENT_PLATFORM_SQL_BACKUP_RESTORE_TEST_URL")
    from datetime import UTC, datetime

    from sqlalchemy import ForeignKey, Integer, Text
    from sqlalchemy.dialects import mysql
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
    from sqlalchemy.schema import CreateTable
    from sqlglot import exp

    from tools.sql_backup_split import BackupSplitOptions, inspect_data, split_backup

    class RestoreBase(DeclarativeBase):
        """只属于本次专用空库，不注册平台metadata。"""

    class RestoreParent(RestoreBase):
        __tablename__ = "restore_parent"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)

    class RestoreChild(RestoreBase):
        __tablename__ = "restore_child"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
        parent_id: Mapped[int] = mapped_column(
            ForeignKey("restore_parent.id", ondelete="RESTRICT", onupdate="RESTRICT")
        )
        observed_at: Mapped[datetime] = mapped_column(mysql.TIMESTAMP(fsp=6))
        payload: Mapped[str] = mapped_column(Text)

    target = explicit_url("AGENT_PLATFORM_SQL_BACKUP_RESTORE_TEST_URL")
    assert not await table_names(target), "合成恢复目标必须是单独新空库，禁止清理已有数据"
    payload = "合成内容;ENGINE=x COLLATE utf8mb4_bin\n引号'与反斜线\\路径"
    instant = datetime(2026, 10, 29, 12, 34, 56, 123456, tzinfo=UTC)
    child_insert = (
        exp.Insert(
            this=exp.to_table("restore_child"),
            expression=exp.Values(
                expressions=[
                    exp.Tuple(
                        expressions=[
                            exp.Literal.number(1),
                            exp.Literal.number(9),
                            exp.Literal.string("2026-10-29 12:34:56.123456"),
                            exp.Literal.string(payload),
                        ]
                    )
                ]
            ),
        ).sql(dialect="mysql")
        + ";"
    )
    parent_insert = (
        exp.Insert(
            this=exp.to_table("restore_parent"),
            expression=exp.Values(expressions=[exp.Tuple(expressions=[exp.Literal.number(9)])]),
        ).sql(dialect="mysql")
        + ";"
    )
    # DDL也故意先子后父；成熟词法/AST整理后应稳定拓扑，数据仍保留子先父原顺序。
    raw = "\n".join(
        [
            str(
                CreateTable(RestoreBase.metadata.tables["restore_child"]).compile(
                    dialect=mysql.dialect()
                )
            )
            + ";",
            str(
                CreateTable(RestoreBase.metadata.tables["restore_parent"]).compile(
                    dialect=mysql.dialect()
                )
            )
            + ";",
            child_insert,
            parent_insert,
        ]
    )
    options = BackupSplitOptions(
        source=tmp_path / "database.sql",
        data=tmp_path / "database-data.sql",
        manifest=tmp_path / "proof.json",
    )
    options.source.write_text(raw)
    report = split_backup(options, {"restore_parent": "合成父表", "restore_child": "合成子表"})
    assert report.hashes_match and report.data_statements == 2
    with options.data.open("rb") as stream:
        assert inspect_data(stream).controls_present
    client = MysqlClient(
        MysqlClientOptions(url=target, container=os.environ.get("AGENT_PLATFORM_SQL_MYSQL_CONTAINER"))
    )
    await asyncio.to_thread(client.import_script, options.source.read_bytes())
    await asyncio.to_thread(client.import_script, options.data.read_bytes())
    engine = create_async_engine(target, poolclass=NullPool, hide_parameters=True)
    try:
        async with async_sessionmaker(engine)() as session:
            child = await session.get(RestoreChild, 1)
            assert child is not None and child.parent_id == 9 and child.payload == payload
            assert await session.get(RestoreParent, 9) is not None
            seconds = await session.scalar(select(func.unix_timestamp(RestoreChild.observed_at)))
            assert seconds is not None and abs(float(seconds) - instant.timestamp()) < 0.000002
    finally:
        await engine.dispose()


async def test_reflection_detects_unique_index_prefix_length() -> None:
    """只在显式隔离结构测试库创建自己的探针表，验证唯一索引前缀漂移可见。"""
    if not os.environ.get("AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL"):
        pytest.skip("索引反射探针需要显式 AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL")
    from sqlalchemy import Column, Index, Integer, String


    target = explicit_url("AGENT_PLATFORM_SCHEMA_CREATE_TEST_URL")
    model = MetaData()
    probe = Table(
        "schema_probe_" + new_id().replace("-", ""),
        model,
        Column("id", Integer, primary_key=True),
        Column("value", String(80)),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
    )
    index = Index("uq_probe_value", probe.c.value, unique=True)
    engine = create_async_engine(target, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(probe.create)
            try:

                def verify_full(sync):
                    reflected = Table(probe.name, MetaData(), autoload_with=sync)
                    assert table_signature(probe, sync.dialect) == table_signature(
                        reflected, sync.dialect
                    )

                await connection.run_sync(verify_full)
                await connection.run_sync(index.drop)
                index.dialect_options["mysql"]["length"] = 4
                await connection.run_sync(index.create)

                def verify_prefix(sync):
                    reflected = Table(probe.name, MetaData(), autoload_with=sync)
                    actual = table_signature(reflected, sync.dialect)
                    assert table_signature(probe, sync.dialect) == actual
                    index.dialect_options["mysql"]["length"] = None
                    assert table_signature(probe, sync.dialect) != actual

                await connection.run_sync(verify_prefix)
            finally:
                await connection.run_sync(probe.drop)
    finally:
        await engine.dispose()
