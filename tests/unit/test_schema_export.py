"""统一 ORM 建表交付、只读漂移检查与结构签名的回归。"""

# ruff: noqa: E402
import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.bootstrap.database import Base
from agent_platform.bootstrap.models import load_models
from agent_platform.bootstrap.schema import SchemaError, explicit_url, table_signature
from tools.schema_export import artifacts, compile_schema, validate_script, write_or_check
from tools.schema_export_mysql import ExportError, MysqlClient, MysqlClientOptions


@pytest.fixture
def metadata() -> MetaData:
    model = MetaData()
    Table("parent", model, Column("id", Integer, primary_key=True, comment="编号"), comment="父表")
    child = Table(
        "child",
        model,
        Column("id", Integer, primary_key=True),
        Column("parent_id", ForeignKey("parent.id")),
        Column("note", String(80), comment="ENGINE=literal"),
    )
    Index("ix_child_parent", child.c.parent_id)
    return model


def test_explicit_url_does_not_read_implicit_configuration(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM_DATABASE_URL", "mysql+asyncmy://user:secret@localhost/application")
    monkeypatch.delenv("MISSING_SCHEMA_URL", raising=False)
    with pytest.raises(SchemaError, match="必须显式设置"):
        explicit_url("MISSING_SCHEMA_URL")


def test_client_keeps_password_in_configuration_and_preserves_target_port():
    client = MysqlClient(
        MysqlClientOptions(
            url=make_url("mysql+asyncmy://user:p%22a%5Css@127.0.0.1:24317/application"),
            container="mysql-client",
        )
    )
    config = client._configuration().decode()
    assert 'host="host.docker.internal"' in config
    assert 'port="24317"' in config
    assert 'password="p\\"a\\\\ss"' in config
    with pytest.raises(ExportError, match="换行"):
        MysqlClient._quote("invalid\npassword")


@pytest.mark.parametrize(
    "extra",
    [
        "DROP TABLE parent;",
        "TRUNCATE TABLE parent;",
        "ALTER TABLE parent ADD a INT;",
        "USE production;",
        "INSERT INTO parent VALUES (1);",
        "CREATE TABLE checkpoints (id INT);",
        "CREATE TABLE alembic_version (version_num VARCHAR(32));",
        "CREATE TABLE risk_result_alembic_version (version_num VARCHAR(32));",
        "/*!40000 ALTER TABLE parent DISABLE KEYS */;",
    ],
)
def test_generated_script_rejects_unrelated_or_destructive_content(metadata, extra):
    script = compile_schema(metadata).decode()
    with pytest.raises(ExportError):
        validate_script(script + extra, metadata)


def test_complete_schema_orders_dependencies_and_preserves_indexes(metadata):
    script = compile_schema(metadata).decode()
    assert script.index("CREATE TABLE parent") < script.index("CREATE TABLE child")
    assert "CREATE INDEX ix_child_parent ON child (parent_id)" in script
    assert "ENGINE=literal" in script
    with pytest.raises(ExportError, match="索引清单"):
        validate_script(
            script.replace("CREATE INDEX ix_child_parent ON child (parent_id);", ""), metadata
        )


def test_manifest_has_one_database_and_no_migration_state():
    load_models()
    generated = artifacts(Base.metadata)
    assert set(generated) == {"schema.sql", "manifest.json"}
    manifest = json.loads(generated["manifest.json"])
    assert manifest["format_version"] == 3
    assert manifest["install_order"] == ["schema.sql"]
    assert len(manifest["artifacts"]) == 1
    entry = manifest["artifacts"][0]
    assert entry["target"] == "application"
    assert len(entry["tables"]) == 67 and "risk_policy_result" in entry["tables"]
    assert "version_table" not in entry and "revision" not in entry
    assert b"alembic_version" not in generated["schema.sql"]
    assert b"INSERT INTO" not in generated["schema.sql"]
    assert b"ENGINE=" not in generated["schema.sql"]


def test_check_is_read_only_and_detects_drift(tmp_path):
    artifact = tmp_path / "schema.sql"
    artifact.write_bytes(b"changed")
    before = artifact.stat().st_mtime_ns
    with pytest.raises(ExportError, match="漂移"):
        write_or_check(tmp_path, {artifact.name: b"expected"}, check=True)
    assert artifact.read_bytes() == b"changed" and artifact.stat().st_mtime_ns == before
    with pytest.raises(ExportError, match="漂移"):
        write_or_check(tmp_path / "absent", {artifact.name: b"expected"}, check=True)
    assert not (tmp_path / "absent").exists()


def test_signature_detects_behavioral_structure_changes(metadata):
    table = metadata.tables["child"]
    before = table_signature(table, mysql.dialect())
    table.c.note.type.length = 81
    assert table_signature(table, mysql.dialect()) != before
    table.c.note.type.length = 80
    assert table_signature(table, mysql.dialect()) == before
    table.c.note.nullable = False
    assert table_signature(table, mysql.dialect()) != before
    table.c.note.nullable = True
    table.indexes.clear()
    assert table_signature(table, mysql.dialect()) != before


def test_signature_preserves_empty_and_absent_defaults():
    model = MetaData()
    table = Table(
        "sample",
        model,
        Column("id", Integer, primary_key=True),
        Column("value", String(20), server_default=""),
    )
    before = table_signature(table, mysql.dialect())
    table.c.value.server_default = None
    assert table_signature(table, mysql.dialect()) != before


def test_signature_normalizes_mysql_null_expression_and_check_reflection():
    """MySQL 反射的 DEFAULT NULL、函数大小写和检查括号不应造成假漂移。"""
    model = MetaData()
    Table(
        "sample",
        model,
        Column("id", Integer, primary_key=True),
        Column("value", String(80), server_default=text("(UUID_TO_BIN(UUID()))")),
        Column("payload", JSON, server_default=text("('{}')")),
        Column("optional", String(80), server_default=text("NULL")),
        CheckConstraint("optional IS NOT NULL", name="optional_not_null"),
    )
    reflected = MetaData()
    Table(
        "sample",
        reflected,
        Column("id", Integer, primary_key=True),
        Column("value", String(80), server_default=text("uuid_to_bin(uuid())")),
        Column("payload", JSON, server_default=text("(_utf8mb4'{}')")),
        Column("optional", String(80)),
        CheckConstraint("( `optional` is not null )", name="optional_not_null"),
    )
    assert table_signature(model.tables["sample"], mysql.dialect()) == table_signature(
        reflected.tables["sample"], mysql.dialect()
    )


def test_signature_preserves_quoted_null_default():
    """字符串默认值 NULL 仍是字符串，不能被当成 SQL NULL。"""
    metadata = MetaData()
    Table("sample", metadata, Column("value", String(80), server_default=text("'NULL'")))
    assert table_signature(metadata.tables["sample"], mysql.dialect())["columns"][0][4] == "NULL"


def test_signature_detects_index_prefix_length_and_order():
    model = MetaData()
    table = Table("sample", model, Column("value", String(80)))
    index = Index("ix_sample_value", table.c.value, unique=True)
    full = table_signature(table, mysql.dialect())
    index.dialect_options["mysql"]["length"] = 4
    assert table_signature(table, mysql.dialect()) != full
    index.dialect_options["mysql"]["length"] = {"value": 4}
    prefixed = table_signature(table, mysql.dialect())
    assert prefixed != full
    index.dialect_options["mysql"]["length"] = None
    index.expressions = [table.c.value.desc()]
    assert table_signature(table, mysql.dialect()) != full


def test_compiled_schema_has_no_layout_trailing_whitespace(metadata):
    script = compile_schema(metadata).decode()
    assert all(line == line.rstrip(" \t") for line in script.splitlines())


def test_layout_cleanup_preserves_multiline_literal_whitespace():
    payload = "首行  \n次行\t \n末尾  "
    model = MetaData()
    Table(
        "sample",
        model,
        Column("value", String(80), server_default=payload, comment=payload),
        comment=payload,
    )
    script = compile_schema(model).decode()
    # 表 COMMENT 由现有词法整理器转义换行；按解析值核对三个正文均未改变。
    from sqlglot import exp

    from tools.sql_delivery import parse_structure

    expression = parse_structure(script)
    assert sum(literal.this == payload for literal in expression.find_all(exp.Literal)) == 3


def test_layout_cleanup_preserves_sql_comment_whitespace():
    from tools.schema_export import _trim_generated_layout

    raw = b"CREATE TABLE sample (  \n value INT,  \n /* comment  \n tail  */ \n other INT\n);"
    cleaned = _trim_generated_layout(raw)
    assert b"sample (\n" in cleaned
    assert b"/* comment  \n tail  */" in cleaned


def test_layout_cleanup_keeps_all_tokens_and_comment_payloads():
    import io

    from tools.schema_export import _trim_generated_layout
    from tools.sql_delivery import iter_statements

    raw = b"CREATE TABLE `sample` (  \n `value` VARCHAR(80) COMMENT 'line  \n tail  ',  \n other INT /* comment  \n tail  */\n);"
    cleaned = _trim_generated_layout(raw)
    before = list(iter_statements(io.BytesIO(raw)))[0]
    after = list(iter_statements(io.BytesIO(cleaned)))[0]
    assert [(token.token_type, token.text, token.comments) for token in before.tokens] == [
        (token.token_type, token.text, token.comments) for token in after.tokens
    ]


def test_signature_ignores_physical_column_order_but_preserves_constraint_order():
    """ORM具名字段不依赖物理列序，但复合索引及主键顺序仍有语义。"""
    from sqlalchemy import PrimaryKeyConstraint

    def build(order, primary):
        table = Table(
            "sample",
            MetaData(),
            *(Column(name, Integer, nullable=False) for name in order),
            PrimaryKeyConstraint(*primary),
        )
        Index("ix_pair", table.c.a, table.c.b)
        return table

    first = build(("a", "b"), ("a", "b"))
    reordered = build(("b", "a"), ("a", "b"))
    assert table_signature(first, mysql.dialect()) == table_signature(reordered, mysql.dialect())
    changed_pk = build(("b", "a"), ("b", "a"))
    assert table_signature(first, mysql.dialect()) != table_signature(changed_pk, mysql.dialect())
    reordered.indexes.clear()
    Index("ix_pair", reordered.c.b, reordered.c.a)
    assert table_signature(first, mysql.dialect()) != table_signature(reordered, mysql.dialect())
