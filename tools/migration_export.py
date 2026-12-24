"""离线交付 SQL Server 和增量 SQL。摘要覆盖实际打包的安装、回填和升级文件。"""

import hashlib
import json
from pathlib import Path
from typing import Final

from sqlalchemy.dialects import mssql, mysql

from agent_platform.adapters.agent_runtime.sqlserver_models import StateBase
from agent_platform.bootstrap import backfill
from agent_platform.bootstrap.ddl import (
    UPGRADES,
    bot_metadata,
    render_ddl,
    sqlserver_metadata,
    upgrade_steps,
)
from agent_platform.bootstrap.migration_plan import MigrationBase, frozen_resources, sources
from agent_platform.bootstrap.schema import SchemaError

# sqlcmd 默认关闭 QUOTED_IDENTIFIER。过滤唯一索引要求安装连接启用以下会话选项。
FILTERED_INDEX_OPTIONS: Final = (
    b"SET QUOTED_IDENTIFIER ON;\n"
    b"SET ANSI_NULLS ON;\n"
    b"SET ANSI_PADDING ON;\n"
    b"SET ANSI_WARNINGS ON;\n"
    b"SET ARITHABORT ON;\n"
    b"SET CONCAT_NULL_YIELDS_NULL ON;\n"
    b"SET NUMERIC_ROUNDABORT OFF;\n\n"
)


def migration_artifacts(mysql_schema: bytes) -> dict[str, bytes]:
    """两套部署 SQL 来自同一模型。MySQL SDK 仍以现有锁版脚本及官方 setup 为准。"""
    root = Path(__file__).resolve().parents[1] / "sql"
    result = {
        "sqlserver/schema.sql": FILTERED_INDEX_OPTIONS
        + render_ddl(sqlserver_metadata(), mssql.dialect()),
        "sqlserver/initialize_agent_persistence.sql": render_ddl(
            StateBase.metadata, mssql.dialect()
        ),
    }
    for prefix, dialect in (("", mysql.dialect()), ("sqlserver/", mssql.dialect())):
        result[f"{prefix}schema_migration.sql"] = render_ddl(MigrationBase.metadata, dialect)
        for plan in UPGRADES:
            steps = upgrade_steps(plan, dialect)
            result[f"{prefix}upgrades/{plan.name}.sql"] = "".join(
                step.sql + ";\n" for step in steps
            ).encode()
    content = result | {
        "schema.sql": mysql_schema,
        "initialize_agent_persistence.sql": (
            root / "initialize_agent_persistence.sql"
        ).read_bytes(),
        "backfill.py": Path(backfill.__file__).read_bytes(),
    }
    names = set(sources(True).values()) | set(sources(False).values())
    names.update({"schema_migration.sql", "sqlserver/schema_migration.sql"})
    checksums = {key: hashlib.sha256(content[key]).hexdigest() for key in sorted(names)}
    result["migration_checksums.json"] = (json.dumps(checksums, indent=2) + "\n").encode()
    result.update(frozen_resources(root))
    if result["revisions/v7/backfill.py.txt"] != content["backfill.py"]:
        raise SchemaError("当前回填实现已改变，请先追加不可变迁移版本")
    from tools.schema_export import compile_schema

    expected = {
        "mysql": compile_schema(bot_metadata(False), incremental=True),
        "sqlserver": FILTERED_INDEX_OPTIONS + render_ddl(bot_metadata(True), mssql.dialect()),
    }
    for engine, script in expected.items():
        if result[f"revisions/v8/{engine}.sql"] != script:
            raise SchemaError(f"v8 {engine} 与 ORM 不一致，请核对升级计划")
    return result
