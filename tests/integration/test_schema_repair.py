"""显式隔离 MySQL 的备份恢复、保留数据修复及中断重入验证；不清理共享库。"""

# ruff: noqa: E402
import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import (
    JSON,
    Column,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    delete,
    null,
    select,
    update,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import registry
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import SchemaError, check_schema, create_schema, explicit_url
from agent_platform.modules.identity.models import Identity
from tools.schema_export_mysql import MysqlClient, MysqlClientOptions
from tools.schema_repair import SchemaRepairService, create_backup_proof
from tools.schema_repair_fingerprint import snapshot_database

pytestmark = pytest.mark.integration


async def test_backup_restore_repair_preserves_rows_and_resumes_after_interruption(
    tmp_path, monkeypatch
):
    if not os.environ.get("AGENT_PLATFORM_SCHEMA_REPAIR_TEST_ADMIN_URL"):
        pytest.skip("需显式隔离维护账号 AGENT_PLATFORM_SCHEMA_REPAIR_TEST_ADMIN_URL；会创建唯一测试库")
    admin_url = explicit_url("AGENT_PLATFORM_SCHEMA_REPAIR_TEST_ADMIN_URL")
    suffix = uuid4().hex[:12]
    source_name, restored_name, archive_name = (
        f"ap_repair_{role}_{suffix}" for role in ("source", "restore", "archive")
    )
    admin = create_async_engine(admin_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(source_name))
            await connection.execute(CreateSchema(restored_name))
    finally:
        await admin.dispose()
    source = create_async_engine(
        admin_url.set(database=source_name), poolclass=NullPool, hide_parameters=True
    )
    restored = create_async_engine(
        admin_url.set(database=restored_name), poolclass=NullPool, hide_parameters=True
    )
    mapping = registry()

    class Legacy:
        """测试历史版本事实。"""

    class Sdk:
        """测试 SDK 原始字节和 JSON。"""

    class Archive:
        """仅本测试使用的归档记录。"""

    metadata = MetaData()
    legacy = Table("alembic_version", metadata, Column("version_num", String(32), primary_key=True))
    sdk = Table(
        "store",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("payload", JSON),
        Column("blob", LargeBinary),
    )
    mapping.map_imperatively(Legacy, legacy)
    mapping.map_imperatively(Sdk, sdk)
    try:
        load_models()
        async with source.begin() as connection:
            await connection.run_sync(create_schema)
            await connection.run_sync(Base.metadata.tables["risk_policy_result"].drop)
            await connection.run_sync(metadata.create_all)
        async with async_sessionmaker(source).begin() as session:
            version = Legacy()
            version.version_num = "historical-value-retained"
            state = Sdk()
            state.id = 7
            state.payload = {"nested": [None, 1, "汉字\\n'"], "flag": True}
            state.blob = bytes(range(256))
            session.add_all(
                [
                    version,
                    state,
                    Identity(
                        tenant_id="repair-test",
                        username="retained",
                        permissions=[],
                        password_hash="synthetic",
                    ),
                ]
            )
        # SQL NULL 与 JSON null 不得在指纹中混同。
        async with async_sessionmaker(source).begin() as session:
            await session.execute(update(Sdk).where(sdk.c.id == 7).values(payload=JSON.NULL))
        json_null_state = await snapshot_database(source)
        async with async_sessionmaker(source).begin() as session:
            await session.execute(update(Sdk).where(sdk.c.id == 7).values(payload=null()))
        sql_null_state = await snapshot_database(source)
        assert json_null_state.tables["store"].content != sql_null_state.tables["store"].content
        async with async_sessionmaker(source).begin() as session:
            await session.execute(
                update(Sdk)
                .where(sdk.c.id == 7)
                .values(payload={"nested": [None, 1, "合成"], "flag": True})
            )
        service = SchemaRepairService(source)
        plan = await service.plan(archive_name)
        with pytest.raises(SchemaError, match="空库"):
            async with source.begin() as connection:
                await connection.run_sync(create_schema)
        client = MysqlClient(
            MysqlClientOptions(
                url=source.url, container=os.environ.get("AGENT_PLATFORM_SCHEMA_REPAIR_MYSQL_CONTAINER")
            )
        )
        dump = tmp_path / "complete.sql"
        await asyncio.to_thread(client.dump_to, dump)
        restore_client = MysqlClient(
            MysqlClientOptions(
                url=restored.url, container=os.environ.get("AGENT_PLATFORM_SCHEMA_REPAIR_MYSQL_CONTAINER")
            )
        )
        await asyncio.to_thread(restore_client.import_file, dump)
        proof = await create_backup_proof(source, restored, dump)
        with pytest.raises(SchemaError, match="写入者"):
            await service.apply(plan, proof, writers_stopped=False)

        real_archive = service._archive

        async def stop_after_result(_):
            raise SchemaError("模拟补表后中断")

        monkeypatch.setattr(service, "_archive", stop_after_result)
        with pytest.raises(SchemaError, match="模拟补表后中断"):
            await service.apply(plan, proof, writers_stopped=True)
        current = await snapshot_database(source)
        assert "risk_policy_result" in current.tables and "alembic_version" in current.tables
        monkeypatch.setattr(service, "_archive", real_archive)

        # 已有不同归档内容必须拒绝并保留源表；只修改本测试创建的合成归档。
        archive = legacy.to_metadata(MetaData(), schema=archive_name)
        mapping.map_imperatively(Archive, archive)
        async with source.begin() as connection:
            await connection.execute(CreateSchema(archive_name))
            await connection.run_sync(archive.create)
        async with async_sessionmaker(source).begin() as session:
            conflicting = Archive()
            conflicting.version_num = "different-synthetic-value"
            session.add(conflicting)
        with pytest.raises(SchemaError, match="拒绝覆盖"):
            await service.apply(plan, proof, writers_stopped=True)
        refused = await snapshot_database(source)
        assert refused.tables["alembic_version"] == plan.before.tables["alembic_version"]
        async with async_sessionmaker(source).begin() as session:
            await session.execute(
                delete(Archive).where(archive.c.version_num == "different-synthetic-value")
            )
        final = await service.apply(plan, proof, writers_stopped=True)
        assert final == await service.apply(plan, proof, writers_stopped=True)
        assert "alembic_version" not in final.tables
        assert final.tables["risk_policy_result"].rows == 0
        assert final.tables["identity"] == plan.before.tables["identity"]
        assert final.tables["store"] == plan.before.tables["store"]
        async with source.connect() as connection:
            await connection.run_sync(check_schema)
        # 真实业务数据改变应拒绝旧计划，不以结构已修复为由忽略内容变化。
        async with async_sessionmaker(source).begin() as session:
            identity = await session.scalar(select(Identity))
            assert identity is not None
            identity.display_name = "changed-after-maintenance"
        with pytest.raises(SchemaError, match="数据变化"):
            await service.verify(plan)
    finally:
        mapping.dispose()
        await source.dispose()
        await restored.dispose()
