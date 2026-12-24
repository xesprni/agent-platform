"""从统一 SQLAlchemy ORM 离线生成当前单库安装 SQL，不连接数据库、不读取业务数据。

``python -m tools.schema_export`` 生成双库建表、增量、状态表脚本与校验清单；``--check``
严格只读比较。真实数据库结构检查由 bootstrap.schema check 负责。
"""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path

from sqlalchemy import MetaData
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlglot import exp

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import SchemaError
from tools.schema_export_mysql import ExportError
from tools.sql_delivery import (
    CreateDefinition,
    format_create,
    iter_statements,
    ordered_creates,
    parse_structure,
)


def validate_script(sql: str, metadata: MetaData) -> None:
    """只接受完整项目 CREATE TABLE/INDEX；拒绝版本表、DML、环境与控制声明。"""
    creates: list[CreateDefinition] = []
    indexes: set[tuple[str, str]] = set()
    expected_indexes = {
        (table.name, str(index.name))
        for table in metadata.tables.values()
        for index in table.indexes
    }
    for statement in iter_statements(io.BytesIO(sql.encode())):
        if any(comment.startswith("!") for comment in statement.comments):
            raise ExportError("交付 SQL 不能含可执行版本注释")
        expression = parse_structure(statement.sql)
        if isinstance(expression, exp.Create) and expression.args.get("kind") == "INDEX":
            index = expression.this
            if not isinstance(index, exp.Index) or not isinstance(
                index.args.get("table"), exp.Table
            ):
                raise ExportError("索引定义无效")
            table = index.args["table"]
            key = (table.name, index.name)
            if table.db or key not in expected_indexes or key in indexes:
                raise ExportError("索引清单不匹配")
            if table.name not in {item.name for item in creates}:
                raise ExportError("索引必须位于所属表之后")
            indexes.add(key)
            continue
        definition = format_create(statement, {})
        if definition.sql != statement.raw:
            raise ExportError("DDL 仍包含显式引擎、字符集或排序声明")
        creates.append(definition)
    if {item.name for item in creates} != set(metadata.tables) or len(creates) != len(
        metadata.tables
    ):
        raise ExportError("生成 DDL 建表清单不匹配")
    if tuple(item.name for item in ordered_creates(creates)) != tuple(
        item.name for item in creates
    ):
        raise ExportError("DDL 必须按稳定外键依赖顺序交付")
    if indexes != expected_indexes:
        raise ExportError("索引清单不匹配")


def _trim_generated_layout(sql: bytes) -> bytes:
    """只清理 token 之间纯空白区域的行尾空格，保留字面量及 SQL 注释原文。"""
    statements = list(iter_statements(io.BytesIO(sql)))
    if len(statements) != 1:
        raise ExportError("生成结构必须是单个完整语句")
    statement = statements[0]
    fragments: list[str] = []
    offset = 0
    for token in statement.tokens:
        gap = statement.sql[offset : token.start]
        # 含注释的间隙不是纯空白；字符串/标识符的完整 token 始终逐字保留。
        fragments.append(re.sub(r"[ \t]+(?=\r?\n)", "", gap) if gap.isspace() else gap)
        fragments.append(statement.sql[token.start : token.end + 1])
        offset = token.end + 1
    fragments.append(statement.sql[offset:])
    return "".join(fragments).encode()


def compile_schema(metadata: MetaData, *, incremental: bool = False) -> bytes:
    """使用 MySQL 官方 SQLAlchemy 方言编译模型，词法整理环境属性，保留全部索引。"""
    dialect = mysql.dialect()
    comments = {name: table.comment for name, table in metadata.tables.items() if table.comment}
    definitions = []
    for table in metadata.tables.values():
        compiled = str(CreateTable(table).compile(dialect=dialect)).strip() + ";"
        statements = list(iter_statements(io.BytesIO(compiled.encode())))
        definitions.append(format_create(statements[0], comments))
    description = (
        "-- 自动生成的增量结构，仅供对应版本升级核对。请由启动迁移器登记回执。"
        if incremental
        else "-- 自动生成：全部项目表共用一个数据库；仅用于明确选定的全新空库。"
    )
    chunks = [
        (description + "\n-- 来源为当前 ORM，继承目标环境默认引擎、字符集和排序规则。").encode()
    ]
    for definition in ordered_creates(definitions):
        chunks.append(_trim_generated_layout(definition.sql))
        table = metadata.tables[definition.name]
        for index in sorted(table.indexes, key=lambda item: str(item.name)):
            chunks.append(
                _trim_generated_layout(
                    (str(CreateIndex(index).compile(dialect=dialect)).strip() + ";").encode()
                )
            )
    content = b"\n\n".join(chunks) + b"\n"
    validate_script(content.decode(), metadata)
    return content


def artifacts(metadata: MetaData) -> dict[str, bytes]:
    """生成单份 DDL 与摘要清单；结构工具不保存迁移版本或业务种子。"""
    content = compile_schema(metadata)
    manifest = {
        "format_version": 3,
        "generator": "python -m tools.schema_export",
        "source": "SQLAlchemy Base.metadata 当前模型",
        "sdk_included": False,
        "business_seed_included": False,
        "install_order": ["schema.sql"],
        "artifacts": [
            {
                "file": "schema.sql",
                "kind": "ddl",
                "target": "application",
                "tables": sorted(metadata.tables),
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        ],
    }
    return {
        "schema.sql": content,
        "manifest.json": (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode(),
    }


def write_or_check(output: Path, generated: dict[str, bytes], *, check: bool) -> None:
    """先完整生成再发布；检查模式不创建目录、不更新时间戳且拒绝缺失文件。"""
    if check:
        drift = [
            name
            for name, content in generated.items()
            if not (output / name).is_file() or (output / name).read_bytes() != content
        ]
        if drift:
            raise ExportError("交付物漂移：" + ", ".join(drift))
        return
    output.mkdir(parents=True, exist_ok=True)
    for name, content in generated.items():
        target = output / name
        if name.startswith("revisions/") and target.exists() and target.read_bytes() != content:
            raise ExportError(f"拒绝覆盖已发布迁移：{name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != content:
            target.write_bytes(content)


def main() -> int:
    """退出码 0 成功，1 编译或校验失败，2 参数错误。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("sql"))
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()
    try:
        load_models()
        from tools.migration_export import migration_artifacts

        generated = artifacts(Base.metadata)
        generated.update(migration_artifacts(generated["schema.sql"]))
        write_or_check(options.output_dir, generated, check=options.check)
    except (ExportError, SchemaError, OSError) as error:
        print(str(error))
        return 1
    print("结构交付检查通过" if options.check else "已生成单库最新结构及摘要清单")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
