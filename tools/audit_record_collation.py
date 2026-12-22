"""受控修复存量 ``audit_record`` 的 utf8mb4 排序规则漂移。

该工具只处理一种已审核的兼容场景：表的列、索引、约束、注释和引擎都与
当前 ORM 一致，唯独表及文本列继承了旧的 ``utf8mb4_*`` 排序规则。它不会
创建、删除或清空表，也不在 API 启动时隐式执行。``apply`` 会先复核只读计划、
停写确认和权限受保护的 mysqldump，再以单条 MySQL DDL 转换字符集排序规则。
DDL 失败时保留现场，不能自动重试。``rollback`` 使用计划中记录的旧排序规则，
同样需要停写确认。两种 DDL 都是显式操作，调用方必须在单独维护窗口执行。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import MetaData, Table, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import explicit_url, table_signature

TABLE_NAME: Final = "audit_record"
TARGET_COLLATION: Final = "utf8mb4_bin"
SUPPORTED_OLD_COLLATIONS: Final = frozenset({"utf8mb4_0900_ai_ci", "utf8mb4_unicode_ci"})


class AuditRecordError(RuntimeError):
    """可安全展示的维护错误，不携带连接 URL 或数据正文。"""


class AuditRecordPlan(BaseModel):
    """只包含目标与摘要，不保存认证材料或审计正文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    database: str
    table: str
    before_collation: str
    target_collation: str
    row_count: int
    row_digest: str
    created_at: str


class BackupInfo(BaseModel):
    """受保护备份文件的证明摘要。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str
    sha256: str
    bytes: int


def _backup_info(path: Path) -> BackupInfo:
    """拒绝软链接和过宽权限的非空备份文件。"""
    if not path.is_file() or path.is_symlink():
        raise AuditRecordError("备份必须为受保护的普通文件")
    if path.stat().st_mode & 0o077:
        raise AuditRecordError("备份文件权限必须为 0600")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    if not size:
        raise AuditRecordError("备份文件不能为空")
    return BackupInfo(path=str(path.resolve()), sha256=digest.hexdigest(), bytes=size)


def _json_value(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple, str, int, float, bool)) or value is None:
        return value
    return str(value)


def _row_digest(connection: Connection) -> tuple[int, str]:
    """按主键读取审计正文摘要，转换排序规则时验证数据未变。"""
    result = connection.execute(
        text(
            """
            SELECT id, uid, tenant_id, actor_id, category, outcome, trace_id,
                   application_id, action, resource_id, payload, created_at
            FROM audit_record
            ORDER BY id
            """
        )
    )
    digest = hashlib.sha256()
    count = 0
    for row in result.mappings():
        payload = json.dumps(
            {key: _json_value(value) for key, value in row.items()},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest.update(payload)
        digest.update(b"\n")
        count += 1
    return count, digest.hexdigest()


def _collation_only_drift(connection: Connection) -> tuple[str, dict[str, Any]]:
    """返回旧排序规则与当前摘要，其他结构差异直接拒绝。"""
    load_models()
    inspector = inspect(connection)
    if TABLE_NAME not in inspector.get_table_names():
        raise AuditRecordError("目标库缺少 audit_record，拒绝自动补表")
    metadata = MetaData()
    actual_table = Table(TABLE_NAME, metadata, autoload_with=connection)
    expected_table = Base.metadata.tables[TABLE_NAME]
    wanted = table_signature(expected_table, connection.dialect)
    actual = table_signature(actual_table, connection.dialect)

    wanted_columns = wanted["columns"]
    actual_columns = actual["columns"]
    if not isinstance(wanted_columns, list) or not isinstance(actual_columns, list):
        raise AuditRecordError("audit_record 列定义无法识别")

    def without_collation(columns: list[object]) -> list[object]:
        return [
            tuple(column[:6]) + (None,) + tuple(column[7:])
            if isinstance(column, tuple) and len(column) >= 8
            else column
            for column in columns
        ]

    differences = [key for key in wanted if wanted[key] != actual[key]]
    if differences != ["columns", "collation"] and set(differences) != {"columns", "collation"}:
        raise AuditRecordError("audit_record 存在非排序规则结构漂移，拒绝自动修复")
    if without_collation(wanted_columns) != without_collation(actual_columns):
        raise AuditRecordError("audit_record 列定义存在非排序规则差异，拒绝自动修复")
    if any(
        wanted[key] != actual[key]
        for key in ("primary_key", "indexes", "foreign_keys", "checks", "comment", "engine")
    ):
        raise AuditRecordError("audit_record 约束、索引、注释或引擎存在差异，拒绝自动修复")

    table_collation = connection.execute(
        text(
            """
            SELECT TABLE_COLLATION
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table
            """
        ),
        {"table": TABLE_NAME},
    ).scalar_one_or_none()
    if not isinstance(table_collation, str) or table_collation not in SUPPORTED_OLD_COLLATIONS:
        raise AuditRecordError("audit_record 当前排序规则不在已审核的兼容范围")
    row_count, row_digest = _row_digest(connection)
    return table_collation, {
        "row_count": row_count,
        "row_digest": row_digest,
    }


def _state(connection: Connection) -> dict[str, Any]:
    collation, digest = _collation_only_drift(connection)
    return {"before_collation": collation, **digest}


async def inspect_target(engine: AsyncEngine) -> dict[str, Any]:
    async with engine.connect() as connection:
        return await connection.run_sync(_state)


async def apply_plan(
    engine: AsyncEngine, plan: AuditRecordPlan, backup: BackupInfo
) -> dict[str, Any]:
    if plan.table != TABLE_NAME or plan.target_collation != TARGET_COLLATION:
        raise AuditRecordError("维护计划不是 audit_record 排序规则计划")
    if not backup.path:
        raise AuditRecordError("必须提供受保护的备份")
    async with engine.begin() as connection:
        current = await connection.run_sync(_state)
        if current != {
            "before_collation": plan.before_collation,
            "row_count": plan.row_count,
            "row_digest": plan.row_digest,
        }:
            raise AuditRecordError("目标结构或数据已变化，拒绝执行维护计划")
        await connection.exec_driver_sql(
            f"ALTER TABLE `{TABLE_NAME}` CONVERT TO CHARACTER SET utf8mb4 COLLATE {TARGET_COLLATION}"
        )
    async with engine.connect() as connection:
        count, digest = await connection.run_sync(_row_digest)
        if count != plan.row_count or digest != plan.row_digest:
            raise AuditRecordError("排序规则转换后审计数据摘要变化，需人工恢复备份")
    return {"status": "applied", "backup": backup.model_dump(), "row_count": plan.row_count}


async def rollback_plan(engine: AsyncEngine, plan: AuditRecordPlan) -> dict[str, Any]:
    if plan.table != TABLE_NAME or plan.before_collation not in SUPPORTED_OLD_COLLATIONS:
        raise AuditRecordError("维护计划不包含可回滚的旧排序规则")
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            f"ALTER TABLE `{TABLE_NAME}` CONVERT TO CHARACTER SET utf8mb4 COLLATE {plan.before_collation}"
        )
    return {"status": "rolled_back", "collation": plan.before_collation}


def _read_plan(path: Path) -> AuditRecordPlan:
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise AuditRecordError("计划文件必须为受保护的普通 0600 文件")
    try:
        return AuditRecordPlan.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as error:
        raise AuditRecordError("维护计划格式无效") from error


def _write_plan(path: Path, plan: AuditRecordPlan) -> None:
    if path.exists() or path.is_symlink() or not path.parent.is_dir():
        raise AuditRecordError("计划输出路径已存在或父目录不存在")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(plan.model_dump_json(indent=2) + "\n")


async def run(options: argparse.Namespace) -> int:
    url = explicit_url(options.url_env)
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        if options.action == "plan":
            state = await inspect_target(engine)
            plan = AuditRecordPlan(
                database=url.database or "",
                table=TABLE_NAME,
                before_collation=state["before_collation"],
                target_collation=TARGET_COLLATION,
                row_count=state["row_count"],
                row_digest=state["row_digest"],
                created_at=datetime.now(UTC).isoformat(),
            )
            if options.output:
                await asyncio.to_thread(_write_plan, Path(options.output), plan)
            print(plan.model_dump_json())
        else:
            if not options.writers_stopped:
                raise AuditRecordError("必须显式确认所有写入者已停止")
            plan = _read_plan(Path(options.plan))
            if options.action == "apply":
                backup = _backup_info(Path(options.backup))
                print(json.dumps(await apply_plan(engine, plan, backup), ensure_ascii=False))
            else:
                print(json.dumps(await rollback_plan(engine, plan), ensure_ascii=False))
        return 0
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "apply", "rollback"))
    parser.add_argument("--url-env", default="AGENT_PLATFORM_DATABASE_URL")
    parser.add_argument("--output")
    parser.add_argument("--plan")
    parser.add_argument("--backup")
    parser.add_argument("--writers-stopped", action="store_true")
    options = parser.parse_args()
    try:
        if options.action == "plan" and not options.output:
            raise AuditRecordError("plan 必须提供 --output 以保留受保护的计划文件")
        if options.action in {"apply", "rollback"} and not options.plan:
            raise AuditRecordError("apply/rollback 必须提供 --plan")
        if options.action == "apply" and not options.backup:
            raise AuditRecordError("apply 必须提供 --backup")
        return asyncio.run(run(options))
    except (AuditRecordError, SQLAlchemyError) as error:
        print(
            str(error)
            if isinstance(error, AuditRecordError)
            else "数据库维护失败；请检查明确目标和受保护配置"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
