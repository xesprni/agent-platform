"""词法拆分、结构边界与历史数据故障恢复；仅使用合成SQL，绝不展示真实备份。"""

# ruff: noqa: E402
import hashlib
import io
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.schema_export_mysql import ExportError
from tools.sql_backup_split import BackupSplitOptions, data_hashes, split_backup
from tools.sql_delivery import (
    SqlDeliveryLimits,
    format_create,
    is_redundant_control,
    iter_statements,
    ordered_creates,
)


def statements(sql: str):
    """合成SQL通过与生产相同的成熟词法边界。"""
    return list(iter_statements(io.BytesIO(sql.encode())))


def test_literal_comments_and_quoted_semicolons_are_not_declarations():
    sql = "CREATE TABLE `t` (`value` varchar(200) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT 'ENGINE=abc; COLLATE utf8mb4_bin' COMMENT '字符集CHARSET;换行\\n') ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='old';"
    output = format_create(statements(sql)[0], {"t": "用途含'引号"}).sql.decode()
    assert "DEFAULT 'ENGINE=abc; COLLATE utf8mb4_bin'" in output
    assert "COMMENT '字符集CHARSET;换行\\n'" in output
    assert "CHARACTER SET utf8mb4" not in output
    assert "COLLATE utf8mb4_bin DEFAULT" not in output
    assert "ENGINE=InnoDB" not in output
    assert "varchar(200) DEFAULT" in output
    assert ") COMMENT=" in output
    assert "  DEFAULT" not in output
    assert len(statements(output)) == 1


def test_multiline_data_bytes_escaped_quotes_and_semicolons_are_preserved():
    data = "INSERT INTO t VALUES('第一行;\\'仍为字符串\n第二行 ENGINE=abc COLLATE utf8mb4_bin', 'a''b');"
    raw = data.encode()
    selected = statements("-- 中文说明\n" + data)
    assert len(selected) == 1
    assert selected[0].raw == raw
    assert hashlib.sha256(selected[0].raw).digest() == hashlib.sha256(raw).digest()


def test_wrapped_controls_are_removed_but_unknown_executable_comments_fail():
    for value in (
        "/*!40101 SET @x=1 */;",
        "/*!40000 ALTER TABLE t DISABLE KEYS */;",
        "LOCK TABLES `t` WRITE;",
        "UNLOCK TABLES;",
    ):
        assert is_redundant_control(statements(value)[0])
    with pytest.raises(ExportError, match="未知可执行"):
        is_redundant_control(statements("/*!50000 INSERT INTO t VALUES ('private') */;")[0])
    with pytest.raises(ExportError, match="未知可执行"):
        list(iter_statements(io.BytesIO(b"/*!50000 DELETE FROM t */")))


@pytest.mark.parametrize(
    "sql", ["INSERT INTO t VALUES ('PRIVATE_SENTINEL", "CREATE TABLE t(id int)"]
)
def test_lexical_failures_never_echo_input(sql):
    with pytest.raises(ExportError) as error:
        statements(sql)
    assert "PRIVATE_SENTINEL" not in str(error.value)
    assert "INSERT" not in str(error.value)


def test_statement_budget_is_explicit_and_fails_closed(monkeypatch):
    monkeypatch.setattr(SqlDeliveryLimits, "MAX_STATEMENT_BYTES", 64)
    with pytest.raises(ExportError, match="上限"):
        statements("INSERT INTO t VALUES ('" + "x" * 64 + "');")


def test_foreign_keys_use_stable_topological_order_and_reject_missing_or_cycles():
    parent = format_create(statements("CREATE TABLE parent(id int PRIMARY KEY);")[0], {})
    child = format_create(
        statements("CREATE TABLE child(id int, FOREIGN KEY(id) REFERENCES parent(id));")[0], {}
    )
    assert [table.name for table in ordered_creates([child, parent])] == ["parent", "child"]
    with pytest.raises(ExportError, match="缺少外键父表"):
        ordered_creates([child])
    left = format_create(
        statements("CREATE TABLE left_table(id int, FOREIGN KEY(id) REFERENCES right_table(id));")[
            0
        ],
        {},
    )
    right = format_create(
        statements("CREATE TABLE right_table(id int, FOREIGN KEY(id) REFERENCES left_table(id));")[
            0
        ],
        {},
    )
    with pytest.raises(ExportError, match="依赖环"):
        ordered_creates([left, right])
    with pytest.raises(ExportError, match="重复"):
        ordered_creates([parent, parent])


def backup_options(tmp_path):
    return BackupSplitOptions(
        source=tmp_path / "database.sql",
        data=tmp_path / "database-data.sql",
        manifest=tmp_path / "database-split-manifest.json",
    )


def mixed_backup():
    return (
        "/*!40101 SET @saved_cs_client=@@character_set_client */;\n"
        "DROP TABLE IF EXISTS child;\n"
        "CREATE TABLE child(id int, payload text COMMENT '列说明', FOREIGN KEY(id) REFERENCES parent(id)) ENGINE=InnoDB;\n"
        "CREATE TABLE parent(id int PRIMARY KEY) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;\n"
        "INSERT INTO parent VALUES (1);\n"
        "INSERT INTO child VALUES (1,'ENGINE=unchanged; COLLATE utf8mb4_bin');\n"
    ).encode()


def test_backup_split_reentry_preserves_existing_data_and_statement_hashes(tmp_path):
    options = backup_options(tmp_path)
    original = mixed_backup()
    options.source.write_bytes(original)
    expected = [
        hashlib.sha256(statement.raw).hexdigest()
        for statement in iter_statements(io.BytesIO(original))
        if statement.keyword == "INSERT"
    ]
    report = split_backup(options, {"child": "子表", "parent": "父表"})
    assert report.data_statements == 2 and report.hashes_match
    with options.data.open("rb") as stream:
        assert data_hashes(stream) == expected
    assert [statement.keyword for statement in iter_statements(options.source.open("rb"))] == [
        "CREATE",
        "CREATE",
    ]
    first_data = options.data.read_bytes()
    repeat = split_backup(options, {"child": "子表", "parent": "父表"})
    assert repeat.reused_data and repeat.data_statements == 2
    assert options.data.read_bytes() == first_data


def test_backup_publish_failure_keeps_original_and_can_resume(tmp_path, monkeypatch):
    options = backup_options(tmp_path)
    original = mixed_backup()
    options.source.write_bytes(original)
    real_replace = os.replace

    def fail_ddl(source, target):
        if target == options.source:
            raise OSError("synthetic publish failure")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", fail_ddl)
    with pytest.raises(ExportError, match="发布失败"):
        split_backup(options, {})
    assert options.source.read_bytes() == original
    assert options.data.exists()
    data_before = options.data.read_bytes()
    monkeypatch.setattr(os, "replace", real_replace)
    report = split_backup(options, {})
    assert report.reused_data and report.hashes_match
    assert options.data.read_bytes() == data_before


def test_existing_different_data_is_never_overwritten(tmp_path):
    options = backup_options(tmp_path)
    original = mixed_backup()
    options.source.write_bytes(original)
    existing = b"INSERT INTO parent VALUES (999);\n"
    options.data.write_bytes(existing)
    with pytest.raises(ExportError, match="不一致"):
        split_backup(options, {})
    assert options.source.read_bytes() == original
    assert options.data.read_bytes() == existing


def test_ddl_only_without_proven_data_cannot_publish_empty_file(tmp_path):
    options = backup_options(tmp_path)
    options.source.write_bytes(b"CREATE TABLE t(id int);")
    with pytest.raises(ExportError, match="拒绝发布空DML"):
        split_backup(options, {})
    assert not options.data.exists()


def test_verified_old_split_can_add_required_restore_controls_without_changing_dml(tmp_path):
    import json

    from tools.sql_backup_split import inspect_data

    options = backup_options(tmp_path)
    options.source.write_bytes(b"CREATE TABLE parent(id int PRIMARY KEY);")
    original_data = b"INSERT INTO parent VALUES (1);\n"
    options.data.write_bytes(original_data)
    expected = data_hashes(io.BytesIO(original_data))
    options.manifest.write_text(
        json.dumps(
            {
                "format_version": 1,
                "original_mixed_sha256": "synthetic",
                "data_statement_sha256": expected,
            }
        )
    )
    split_backup(options, {})
    with options.data.open("rb") as stream:
        proof = inspect_data(stream)
    assert proof.controls_present
    assert list(proof.hashes) == expected
    data_with_controls = options.data.read_bytes()
    split_backup(options, {})
    assert options.data.read_bytes() == data_with_controls


def test_restore_settings_cannot_inject_extra_commands_or_omit_suffix():
    from tools.sql_backup_split import RestoreControls, inspect_data

    valid = (
        RestoreControls.prefix() + b"INSERT INTO parent VALUES (1);\n" + RestoreControls.suffix()
    )
    assert inspect_data(io.BytesIO(valid)).controls_present
    with pytest.raises(ExportError, match="不完整"):
        inspect_data(io.BytesIO(RestoreControls.prefix() + b"INSERT INTO parent VALUES (1);\n"))
    with pytest.raises(ExportError):
        inspect_data(io.BytesIO(valid + b"SET @unexpected = 1;"))


def test_unknown_original_sql_mode_does_not_get_silently_discarded(tmp_path):
    options = backup_options(tmp_path)
    original = b"/*!40101 SET SQL_MODE='NO_BACKSLASH_ESCAPES' */;\n" + mixed_backup()
    options.source.write_bytes(original)
    with pytest.raises(ExportError, match="SQL_MODE"):
        split_backup(options, {})
    assert options.source.read_bytes() == original
    assert not options.data.exists()


@pytest.mark.parametrize(
    "control",
    [
        "SET SQL_MODE=CONCAT('NO_BACKSLASH_ESCAPES');",
        "SET SQL_MODE=0;",
        "SET SQL_MODE=DEFAULT;",
        "SET @@SESSION.SQL_MODE=@unverified;",
        "SET TIME_ZONE=CONCAT('+', '08:00');",
        "SET TIME_ZONE=0;",
        "SET @@GLOBAL.SQL_MODE='NO_AUTO_VALUE_ON_ZERO';",
        "/*!40101 SET SQL_MODE=CONCAT('synthetic-private-mode') */;",
    ],
)
def test_dynamic_or_numeric_dump_modes_fail_before_publication(tmp_path, control):
    """不能把非固定模式静默换成恢复默认；原mixed与输出均不受失败影响。"""
    options = backup_options(tmp_path)
    original = control.encode() + b"\n" + mixed_backup()
    options.source.write_bytes(original)
    with pytest.raises(ExportError) as error:
        split_backup(options, {})
    assert "synthetic-private-mode" not in str(error.value)
    assert options.source.read_bytes() == original
    assert not options.data.exists() and not options.manifest.exists()


@pytest.mark.parametrize("invalid_manifest", ["[]", '"synthetic-private-manifest"', "null", "42"])
def test_non_object_manifest_is_controlled_and_never_replaced(tmp_path, invalid_manifest):
    """合法JSON也必须是对象；错误不泄露证明清单原文或改动原备份。"""
    options = backup_options(tmp_path)
    original = mixed_backup()
    options.source.write_bytes(original)
    options.manifest.write_text(invalid_manifest)
    with pytest.raises(ExportError) as error:
        split_backup(options, {})
    assert "synthetic-private-manifest" not in str(error.value)
    assert options.source.read_bytes() == original
    assert options.manifest.read_text() == invalid_manifest
    assert not options.data.exists()


def test_standard_dump_mode_save_and_trailing_restore_are_accepted(tmp_path):
    """标准保存/固定模式/末尾恢复可拆分；已审核索引包装不进入严格SET解析。"""
    options = backup_options(tmp_path)
    original = (
        b"/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;\n"
        b"/*!40103 SET TIME_ZONE='+00:00' */;\n"
        b"/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;\n"
        + mixed_backup()
        + b"/*!40000 ALTER TABLE child ENABLE KEYS */;\n"
        b"/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;\n"
        b"/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;\n"
    )
    options.source.write_bytes(original)
    assert split_backup(options, {}).data_statements == 2


@pytest.mark.parametrize("after_data", [False, True])
def test_unknown_restored_mode_cannot_precede_more_data(tmp_path, after_data):
    """旧模式只允许在所有数据后恢复，不能再用未知解析环境解释后续DML。"""
    options = backup_options(tmp_path)
    restore = b"/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;\n"
    original = (
        mixed_backup() + restore + b"INSERT INTO parent VALUES (2);\n"
        if after_data
        else restore + mixed_backup()
    )
    options.source.write_bytes(original)
    with pytest.raises(ExportError):
        split_backup(options, {})
    assert options.source.read_bytes() == original
    assert not options.data.exists() and not options.manifest.exists()
