"""显式、窄范围的现有库维护：补结果表，验证后归档旧项目版本表。

默认不连接隐式配置；plan 只读，apply 必须有停写确认、原计划和真实恢复证明。
DDL 不能事务回滚；中断后用同一计划重新检查现场，绝不清库、覆盖归档或重放业务。
本工具不用于应用启动、Agent 工具或任意结构升级。用法见 tools/schema_repair.md。
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import MetaData, Table, inspect, select
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.orm import registry
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import (
    SchemaDefaults,
    SchemaError,
    check_schema,
    explicit_url,
    table_signature,
)
from tools.schema_repair_fingerprint import (
    DatabaseFingerprint,
    fingerprint_table,
    snapshot_database,
)


class RepairDefaults:
    """此工具只处理已审核的两种对象，不接受用户扩展白名单。"""

    RESULT_TABLE: Final = "risk_policy_result"
    LEGACY_TABLE: Final = "alembic_version"
    LEGACY_MAX_ROWS: Final = 100
    TIMEOUT_SECONDS: Final = 600


class DatabaseTarget(BaseModel):
    """不含用户及密码的精确数据库目标。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    host: str
    port: int
    database: str

    @classmethod
    def from_url(cls, url: URL) -> "DatabaseTarget":
        """从明确 URL 提取目标；不解析或展示认证材料。"""
        if not url.host or not url.database:
            raise SchemaError("维护目标必须包含主机和库名")
        return cls(host=url.host, port=url.port or 3306, database=url.database)


class RepairPlan(BaseModel):
    """停写后生成的完整基线；相同计划支持已核验的中断后继续。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    target: DatabaseTarget
    archive_schema: str
    before: DatabaseFingerprint


class BackupProof(BaseModel):
    """完整文件的摘要和独立恢复后的比对证据；不包含备份正文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source: DatabaseTarget
    restored: DatabaseTarget
    dump_path: str
    dump_sha256: str
    dump_bytes: int
    baseline: DatabaseFingerprint


def file_digest(path: Path) -> tuple[str, int]:
    """分块核对备份原件；空文件和过宽权限拒绝作为证明。"""
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise SchemaError("备份必须为受保护的普通 0600 文件")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    if not size:
        raise SchemaError("备份文件为空")
    return digest.hexdigest(), size


def preflight_evidence(path: Path) -> None:
    """副作用之前检查回执路径；最终独占创建仍防止预检后的并发覆盖。"""
    if path.exists() or path.is_symlink() or not path.parent.is_dir():
        raise SchemaError("回执路径必须未占用且父目录存在")
    if not os.access(path.parent, os.W_OK):
        raise SchemaError("回执目录不可写")


def write_evidence(path: Path, evidence: BaseModel) -> None:
    """只创建新 0600 证据文件；已有文件不覆盖，避免丢失原始维护依据。"""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(evidence.model_dump_json(indent=2) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _validate_archive_name(name: str, source: str) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) or name == source:
        raise SchemaError("归档 schema 必须为与应用库不同的明确小写名称")
    if name in {"mysql", "sys", "information_schema", "performance_schema"}:
        raise SchemaError("不能使用系统 schema 归档")


def _validate_known_structure(connection: Connection) -> None:
    """仅缺结果表/多旧版本表可接受；其余表、视图和真实属性漂移立即拒绝。"""
    load_models()
    inspector = inspect(connection)
    names = set(inspector.get_table_names())
    expected = set(Base.metadata.tables)
    if (
        expected - names - {RepairDefaults.RESULT_TABLE}
        or names - expected - SchemaDefaults.SDK_TABLES - {RepairDefaults.LEGACY_TABLE}
        or inspector.get_view_names()
    ):
        raise SchemaError("发现白名单以外的结构差异，拒绝维护")
    for name in sorted(expected & names):
        table = Table(name, MetaData(), autoload_with=connection)
        if table_signature(table, connection.dialect) != table_signature(
            Base.metadata.tables[name], connection.dialect
        ):
            raise SchemaError(f"表 {name} 有真实结构差异，拒绝维护")


def _validate_dependencies(connection: Connection, database: str) -> None:
    """读取 information_schema 元数据，拒绝未支持的例程/触发器/事件及跨表依赖。"""
    metadata = MetaData()
    # 这些元数据不是业务持久化，仍只使用 SQLAlchemy 反射与表达式。
    for name, column in (
        ("TRIGGERS", "TRIGGER_SCHEMA"),
        ("ROUTINES", "ROUTINE_SCHEMA"),
        ("EVENTS", "EVENT_SCHEMA"),
    ):
        table = Table(name, metadata, schema="information_schema", autoload_with=connection)
        if connection.execute(
            select(table.c[column]).where(table.c[column] == database).limit(1)
        ).first():
            raise SchemaError("目标包含触发器、例程或事件，需要另行评审完整恢复与依赖")
    keys = Table(
        "KEY_COLUMN_USAGE", metadata, schema="information_schema", autoload_with=connection
    )
    inbound = (
        select(keys.c.TABLE_NAME)
        .where(
            keys.c.REFERENCED_TABLE_SCHEMA == database,
            keys.c.REFERENCED_TABLE_NAME == RepairDefaults.LEGACY_TABLE,
        )
        .limit(1)
    )
    if connection.execute(inbound).first():
        raise SchemaError("历史版本表存在入站外键，不允许归档移除")
    views = Table(
        "VIEW_TABLE_USAGE", metadata, schema="information_schema", autoload_with=connection
    )
    if connection.execute(
        select(views.c.VIEW_NAME)
        .where(
            views.c.TABLE_SCHEMA == database,
            views.c.TABLE_NAME == RepairDefaults.LEGACY_TABLE,
        )
        .limit(1)
    ).first():
        raise SchemaError("历史版本表存在视图依赖，不允许归档移除")
    if RepairDefaults.LEGACY_TABLE in inspect(connection).get_table_names():
        table = Table(RepairDefaults.LEGACY_TABLE, MetaData(), autoload_with=connection)
        if (
            table.foreign_keys
            or tuple(table.columns.keys()) != ("version_num",)
            or tuple(column.name for column in table.primary_key.columns) != ("version_num",)
        ):
            raise SchemaError("历史版本表定义超出已审核范围")


async def create_backup_proof(
    source: AsyncEngine, restored: AsyncEngine, dump: Path
) -> BackupProof:
    """必须在另一明确目标实际导入后调用；逐表结构/主键/正文摘要均相同才返回。"""
    source_target = DatabaseTarget.from_url(source.url)
    restored_target = DatabaseTarget.from_url(restored.url)
    if source_target == restored_target:
        raise SchemaError("恢复证明不能使用源数据库自身")
    before = await snapshot_database(source)
    after = await snapshot_database(restored)
    if before != after:
        raise SchemaError("独立恢复的结构或数据摘要不一致")
    digest, size = await asyncio.to_thread(file_digest, dump)
    resolved = await asyncio.to_thread(dump.resolve)
    return BackupProof(
        source=source_target,
        restored=restored_target,
        dump_path=str(resolved),
        dump_sha256=digest,
        dump_bytes=size,
        baseline=before,
    )


class SchemaRepairService:
    """复用明确连接池的维护服务；调用者独占维护窗口并负责释放池。"""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.target = DatabaseTarget.from_url(engine.url)

    async def plan(self, archive_schema: str) -> RepairPlan:
        """只读核对并保存停写基线；归档目标必须尚不存在。"""
        _validate_archive_name(archive_schema, self.target.database)
        async with self.engine.connect() as connection:
            await connection.run_sync(_validate_known_structure)
            await connection.run_sync(_validate_dependencies, self.target.database)
            exists = await connection.run_sync(
                lambda sync: archive_schema in inspect(sync).get_schema_names()
            )
            if exists:
                raise SchemaError("归档 schema 已存在，必须选择新的明确目标")
        before = await snapshot_database(self.engine)
        legacy = before.tables.get(RepairDefaults.LEGACY_TABLE)
        if legacy is not None and legacy.rows > RepairDefaults.LEGACY_MAX_ROWS:
            raise SchemaError("历史版本表超出归档行数预算")
        return RepairPlan(target=self.target, archive_schema=archive_schema, before=before)

    async def _check_state(self, plan: RepairPlan) -> DatabaseFingerprint:
        if plan.target != self.target:
            raise SchemaError("维护计划与实际目标不一致")
        _validate_archive_name(plan.archive_schema, self.target.database)
        async with self.engine.connect() as connection:
            await connection.run_sync(_validate_known_structure)
            await connection.run_sync(_validate_dependencies, self.target.database)
        current = await snapshot_database(self.engine)
        mutable = {RepairDefaults.LEGACY_TABLE, RepairDefaults.RESULT_TABLE}
        if {name: value for name, value in current.tables.items() if name not in mutable} != {
            name: value for name, value in plan.before.tables.items() if name not in mutable
        }:
            raise SchemaError("已有业务或 SDK 数据变化，拒绝继续维护")
        result = current.tables.get(RepairDefaults.RESULT_TABLE)
        original_result = plan.before.tables.get(RepairDefaults.RESULT_TABLE)
        if original_result is not None and result != original_result:
            raise SchemaError("原有结果表数据发生变化")
        if original_result is None and result is not None and result.rows:
            raise SchemaError("新结果表已有数据，拒绝继续维护")
        legacy = current.tables.get(RepairDefaults.LEGACY_TABLE)
        if legacy is not None and legacy != plan.before.tables.get(RepairDefaults.LEGACY_TABLE):
            raise SchemaError("历史版本表与原计划不同")
        return current

    async def _archive(self, plan: RepairPlan) -> None:
        expected = plan.before.tables.get(RepairDefaults.LEGACY_TABLE)
        if expected is None:
            return
        if expected.rows > RepairDefaults.LEGACY_MAX_ROWS:
            raise SchemaError("历史版本表超出归档行数预算")
        async with self.engine.begin() as connection:

            def prepare(sync):
                inspector = inspect(sync)
                if plan.archive_schema not in inspector.get_schema_names():
                    sync.execute(CreateSchema(plan.archive_schema))
                inspector = inspect(sync)
                if inspector.get_view_names(schema=plan.archive_schema) or set(
                    inspector.get_table_names(schema=plan.archive_schema)
                ) - {RepairDefaults.LEGACY_TABLE}:
                    raise SchemaError("归档目标包含非预期对象")
                source_exists = inspector.has_table(RepairDefaults.LEGACY_TABLE)
                source = (
                    Table(RepairDefaults.LEGACY_TABLE, MetaData(), autoload_with=sync)
                    if source_exists
                    else None
                )
                if not inspector.has_table(RepairDefaults.LEGACY_TABLE, schema=plan.archive_schema):
                    if source is None:
                        raise SchemaError("源版本表与归档都不存在，停止维护")
                    destination = source.to_metadata(MetaData(), schema=plan.archive_schema)
                    destination.create(sync, checkfirst=False)
                destination = Table(
                    RepairDefaults.LEGACY_TABLE,
                    MetaData(),
                    schema=plan.archive_schema,
                    autoload_with=sync,
                )
                return source, destination

            source, destination = await connection.run_sync(prepare)
        archived = await fingerprint_table(self.engine, destination)
        if archived != expected:
            if (
                source is None
                or archived.rows
                or archived.structure != expected.structure
                or archived.column_order != expected.column_order
            ):
                raise SchemaError("归档表非空或结构不同，拒绝覆盖")
            mapping = registry()

            class LegacySource:
                """保留原类型的旧版本记录。"""

            class LegacyArchive:
                """独立归档 schema 中的旧版本记录。"""

            mapping.map_imperatively(LegacySource, source)
            mapping.map_imperatively(LegacyArchive, destination)
            try:
                async with async_sessionmaker(self.engine).begin() as session:
                    rows = (
                        await session.scalars(
                            select(LegacySource).limit(RepairDefaults.LEGACY_MAX_ROWS + 1)
                        )
                    ).all()
                    if len(rows) > RepairDefaults.LEGACY_MAX_ROWS:
                        raise SchemaError("历史版本表超出归档预算")
                    for row in rows:
                        copied = LegacyArchive()
                        for column in source.columns:
                            setattr(copied, column.name, getattr(row, column.name))
                        session.add(copied)
            finally:
                mapping.dispose()
            archived = await fingerprint_table(self.engine, destination)
        if archived != expected:
            raise SchemaError("归档数据验证失败；保留源表，不执行移除")
        if source is not None:
            if await fingerprint_table(self.engine, source) != expected:
                raise SchemaError("归档期间源表变化；保留源表")
            # DDL 隐式提交；失败不自动重试，同一计划再次执行会先检查真实状态。
            async with self.engine.begin() as connection:
                await connection.run_sync(source.drop, checkfirst=False)

    async def apply(
        self, plan: RepairPlan, proof: BackupProof, *, writers_stopped: bool
    ) -> DatabaseFingerprint:
        """验证恢复证明后精确维护；异常保持现场，调用方记录失败并人工检查后重入。"""
        if not writers_stopped:
            raise SchemaError("必须明确确认所有写入者已停止")
        if (
            proof.source != self.target
            or proof.baseline != plan.before
            or proof.restored == proof.source
        ):
            raise SchemaError("备份恢复证明与维护计划不匹配")
        if await asyncio.to_thread(file_digest, Path(proof.dump_path)) != (
            proof.dump_sha256,
            proof.dump_bytes,
        ):
            raise SchemaError("备份原件与恢复证明不匹配")
        async with asyncio.timeout(RepairDefaults.TIMEOUT_SECONDS):
            current = await self._check_state(plan)
            if RepairDefaults.RESULT_TABLE not in current.tables:
                async with self.engine.begin() as connection:
                    await connection.run_sync(
                        Base.metadata.tables[RepairDefaults.RESULT_TABLE].create, checkfirst=False
                    )
            await self._archive(plan)
            return await self.verify(plan)

    async def verify(self, plan: RepairPlan) -> DatabaseFingerprint:
        """只读验证最终结构、全部旧数据和归档；成功不代表结果投递已经验收。"""
        current = await self._check_state(plan)
        async with self.engine.connect() as connection:
            await connection.run_sync(check_schema)
            expected = plan.before.tables.get(RepairDefaults.LEGACY_TABLE)
            if expected is not None:
                archive = await connection.run_sync(
                    lambda sync: Table(
                        RepairDefaults.LEGACY_TABLE,
                        MetaData(),
                        schema=plan.archive_schema,
                        autoload_with=sync,
                    )
                )
                if await fingerprint_table(self.engine, archive) != expected:
                    raise SchemaError("最终归档验证失败")
        return current


async def _run(options: argparse.Namespace) -> None:
    await asyncio.to_thread(preflight_evidence, Path(options.output))
    engine = create_async_engine(
        explicit_url(options.url_env), poolclass=NullPool, hide_parameters=True
    )
    try:
        service = SchemaRepairService(engine)
        evidence: BaseModel
        if options.action == "plan":
            evidence = await service.plan(options.archive_schema)
        elif options.action == "snapshot":
            evidence = await snapshot_database(engine)
        elif options.action == "prove-backup":
            restored = create_async_engine(
                explicit_url(options.restore_url_env), poolclass=NullPool, hide_parameters=True
            )
            try:
                evidence = await create_backup_proof(engine, restored, Path(options.dump))
            finally:
                await restored.dispose()
        else:
            plan = RepairPlan.model_validate_json(
                await asyncio.to_thread(Path(options.plan).read_text)
            )
            if options.action == "apply":
                proof = BackupProof.model_validate_json(
                    await asyncio.to_thread(Path(options.proof).read_text)
                )
                evidence = await service.apply(plan, proof, writers_stopped=options.writers_stopped)
            else:
                evidence = await service.verify(plan)
        await asyncio.to_thread(write_evidence, Path(options.output), evidence)
    finally:
        await engine.dispose()


def main() -> int:
    """只输出完成状态或安全错误，SQLAlchemy/系统异常原文不进入终端。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "snapshot", "prove-backup", "apply", "verify"))
    parser.add_argument("--url-env", default="AGENT_PLATFORM_DATABASE_URL")
    parser.add_argument("--archive-schema")
    parser.add_argument("--restore-url-env")
    parser.add_argument("--dump")
    parser.add_argument("--plan")
    parser.add_argument("--proof")
    parser.add_argument("--writers-stopped", action="store_true")
    parser.add_argument("--output", required=True)
    options = parser.parse_args()
    requirements = {
        "plan": ("archive_schema",),
        "prove-backup": ("restore_url_env", "dump"),
        "apply": ("plan", "proof"),
        "verify": ("plan",),
    }
    if any(not getattr(options, field) for field in requirements.get(options.action, ())):
        parser.error("当前操作缺少必要的显式计划、备份或目标参数")
    try:
        asyncio.run(_run(options))
    except (
        SchemaError,
        SQLAlchemyError,
        OSError,
        TimeoutError,
        ValidationError,
        json.JSONDecodeError,
    ) as error:
        print(
            str(error)
            if isinstance(error, SchemaError)
            else "维护失败；保留现场并检查受保护的计划与连接配置"
        )
        return 1
    print("维护操作完成；证据已保存，未输出业务正文")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
