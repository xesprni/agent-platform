"""环境声明整理不得改变表达式语义，最终交付重跑不改公开文件身份。"""

# ruff: noqa: E402
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.schema_export_mysql import ExportError
from tools.sql_backup_split import BackupSplitOptions, split_backup
from tools.sql_delivery import format_create, iter_statements


@pytest.mark.parametrize(
    "definition",
    [
        "CREATE TABLE t(value VARCHAR(20), CHECK(value COLLATE utf8mb4_bin = 'x'));",
        "CREATE TABLE t(value VARCHAR(20) DEFAULT ('x' COLLATE utf8mb4_bin));",
    ],
)
def test_expression_collation_fails_instead_of_changing_constraint_semantics(definition):
    statement = next(iter_statements(io.BytesIO(definition.encode())))
    with pytest.raises(ExportError, match="表达式COLLATE"):
        format_create(statement, {})


def test_reentry_preserves_all_three_published_file_identities(tmp_path):
    options = BackupSplitOptions(
        source=tmp_path / "database.sql",
        data=tmp_path / "database-data.sql",
        manifest=tmp_path / "proof.json",
    )
    options.source.write_bytes(
        b"CREATE TABLE t(id INT PRIMARY KEY) ENGINE=InnoDB;\nINSERT INTO t VALUES (1);\n"
    )
    split_backup(options, {"t": "合成表"})
    paths = [options.source, options.data, options.manifest]
    before = {
        path.name: (path.stat().st_ino, path.stat().st_mtime_ns, path.stat().st_size)
        for path in paths
    }
    split_backup(options, {"t": "合成表"})
    after = {
        path.name: (path.stat().st_ino, path.stat().st_mtime_ns, path.stat().st_size)
        for path in paths
    }
    assert before == after
