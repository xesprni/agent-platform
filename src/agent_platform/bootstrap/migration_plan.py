"""可离线校验的双引擎迁移版本和打包资源，回执独立于业务版本及 SDK 自有版本。"""

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from sqlalchemy import String
from sqlalchemy.dialects import mssql, mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from agent_platform.bootstrap.ddl import UPGRADES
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
        **{step.name: f"{prefix}upgrades/{step.name}.sql" for step in UPGRADES},
        "perf_backfill": "backfill.py",
        "agent_persistence": f"{prefix}initialize_agent_persistence.sql",
    }


@lru_cache(maxsize=2)
def revisions(sqlserver: bool) -> tuple[Revision, ...]:
    """每进程首次校验完整资源，文件缺失或打包不一致时禁止初始化。"""
    import json

    root = sql_resources()
    engine = "sqlserver" if sqlserver else "mysql"
    checks = json.loads(root.joinpath("migration_checksums.json").read_bytes())
    ledger = "sqlserver/schema_migration.sql" if sqlserver else "schema_migration.sql"
    ledger_digest = sha256(root.joinpath(ledger).read_bytes()).hexdigest()
    if checks.get(ledger) != ledger_digest:
        raise SchemaError("迁移回执结构校验和不一致")
    result = []
    for version, (name, path) in enumerate(sources(sqlserver).items(), start=1):
        resource = (
            files("agent_platform.bootstrap").joinpath(path)
            if path == "backfill.py"
            else root.joinpath(path)
        )
        digest = sha256(resource.read_bytes()).hexdigest()
        if checks.get(path) != digest:
            raise SchemaError(f"迁移资源校验和不一致：{path}")
        if name == "baseline":
            digest = sha256((digest + ledger_digest).encode()).hexdigest()
        result.append(Revision(version, name, digest, engine))
    return tuple(result)
