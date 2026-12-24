"""可离线校验的双引擎迁移版本和打包资源，回执独立于业务版本及 SDK 自有版本。"""

import json
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Final

from sqlalchemy import String
from sqlalchemy.dialects import mssql, mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from agent_platform.bootstrap.schema import SchemaError


class MigrationBase(DeclarativeBase):
    """项目结构版本与业务 ORM 分开反射，兼容未升级的原 67 张表。"""


class MigrationRecord(MigrationBase):
    """仅成功且提交的步骤有回执，禁止覆盖旧版本校验和。"""

    __tablename__ = "schema_migration"
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(64))
    checksum: Mapped[str] = mapped_column(String(64))
    engine: Mapped[str] = mapped_column(String(16))
    executed_at: Mapped[datetime] = mapped_column(
        mysql.DATETIME(fsp=6).with_variant(mssql.DATETIME2(precision=6), "mssql")
    )


@dataclass(frozen=True)
class Revision:
    """文件名和内容共同确定该步校验和，回填版本还绑定实现源码。"""

    version: int
    name: str
    checksum: str
    engine: str


def sql_resources() -> Traversable:
    """wheel 内直接读取，editable 安装回退至当前源码树，不依赖启动目录。"""
    bundled = files("agent_platform").joinpath("sql")
    return bundled if bundled.is_dir() else Path(__file__).resolve().parents[3] / "sql"


def sources(sqlserver: bool) -> dict[str, str]:
    """基线包含独立版本表，SDK 脚本为同一逻辑步骤的 DBA 等价交付物。"""
    prefix = "sqlserver/" if sqlserver else ""
    return {
        "baseline": f"{prefix}schema.sql",
        **{name: f"{prefix}upgrades/{name}.sql" for name in ("perf_p0", "perf_p1", "perf_p2")},
        "perf_backfill": "backfill.py",
        "agent_persistence": f"{prefix}initialize_agent_persistence.sql",
    }


# 此摘要只在追加版本时显式更新，导出器无权重写。旧快照保留原发布字节。
REVISION_MANIFEST: Final = "d3070a5a82bf8a6f227e6696f37aa43bbde5ca93efdb1b5689bb3427e98d399c"
LEGACY: Final = "v1-v6"


def frozen_resources(root: Traversable) -> dict[str, bytes]:
    """核对全部不可变资源，包括离线交付目录，避免导出覆盖或接受被篡改的旧摘要。"""
    directory = root.joinpath("revisions")
    raw = directory.joinpath("checksums.json").read_bytes()
    if sha256(raw).hexdigest() != REVISION_MANIFEST:
        raise SchemaError("不可变迁移清单校验和冲突")
    result = {"revisions/checksums.json": raw}
    for path, expected in json.loads(raw).items():
        content = directory.joinpath(path).read_bytes()
        if sha256(content).hexdigest() != expected:
            raise SchemaError(f"不可变迁移校验和冲突：{path}")
        result[f"revisions/{path}"] = content
    return result


def revision_chain(root: Traversable, sqlserver: bool) -> tuple[Revision, ...]:
    """v1..v6 严格复用 0380a61 的原算法。全量脚本的变化只影响新装校验。"""
    snapshots = frozen_resources(root)
    prefix = "sqlserver/" if sqlserver else ""
    engine = "sqlserver" if sqlserver else "mysql"
    checks = json.loads(snapshots[f"revisions/{LEGACY}/migration_checksums.json"])
    result = []
    for version, (name, path) in enumerate(sources(sqlserver).items(), start=1):
        digest = checks[path]
        if name == "baseline":
            digest = sha256((digest + checks[prefix + "schema_migration.sql"]).encode()).hexdigest()
        result.append(Revision(version, name, digest, engine))
    material = snapshots["revisions/v7/backfill.py.txt"]
    if sqlserver:
        # v7 目标结构与摘要在 778ee909 已发布。仅改变分批执行方式，保持唯一合法回执。
        # 当前执行脚本和原始字节都由固定清单独立校验，禁止接受任意替代摘要。
        material += snapshots["revisions/v7/legacy/state.sql"]
    result.append(Revision(7, "projection_and_state", sha256(material).hexdigest(), engine))
    script = snapshots[f"revisions/v8/{engine}.sql"]
    result.append(Revision(8, "bot_fleet", sha256(script).hexdigest(), engine))
    return tuple(result)


@lru_cache(maxsize=2)
def revisions(sqlserver: bool) -> tuple[Revision, ...]:
    """当前全量文件另行核验，不能将它们的摘要写入已发布版本。"""
    root = sql_resources()
    checks = json.loads(root.joinpath("migration_checksums.json").read_bytes())
    ledger = "sqlserver/schema_migration.sql" if sqlserver else "schema_migration.sql"
    for path in (*sources(sqlserver).values(), ledger):
        resource = (
            files("agent_platform.bootstrap").joinpath(path)
            if path == "backfill.py"
            else root.joinpath(path)
        )
        if checks.get(path) != sha256(resource.read_bytes()).hexdigest():
            raise SchemaError(f"当前安装资源校验和不一致：{path}")
    if (
        checks.get("backfill.py")
        != sha256(root.joinpath("revisions/v7/backfill.py.txt").read_bytes()).hexdigest()
    ):
        raise SchemaError("当前回填实现与已登记版本不一致，请追加迁移")
    return revision_chain(root, sqlserver)
