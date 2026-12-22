"""维护指纹类型边界、受保护证据及非预期结构拒绝回归。"""

# ruff: noqa: E402
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.bootstrap.schema import (
    SchemaError,
    _legacy_collation_compatible,
)
from tools.schema_repair import DatabaseTarget, _validate_archive_name, file_digest, write_evidence
from tools.schema_repair_fingerprint import canonical_value, digest_bytes


@pytest.mark.parametrize(
    "value", ["abc", b"abc", 1, True, 1.0, Decimal("1.00"), datetime(2026, 1, 1), None]
)
def test_canonical_values_preserve_type_boundaries(value):
    assert digest_bytes(canonical_value(value)) != digest_bytes(
        canonical_value(str(value))
    ) or isinstance(value, str)


def test_nested_json_is_stable_but_list_order_matters():
    assert canonical_value({"b": [None, True], "a": 1}) == canonical_value(
        {"a": 1, "b": [None, True]}
    )
    assert canonical_value([1, 2]) != canonical_value([2, 1])
    with pytest.raises(SchemaError):
        canonical_value(float("nan"))
    with pytest.raises(SchemaError):
        canonical_value(object())


def test_backup_proof_requires_private_nonempty_regular_file(tmp_path):
    path = tmp_path / "backup.sql"
    path.write_bytes(b"synthetic")
    path.chmod(0o600)
    assert file_digest(path)[1] == 9
    path.chmod(0o644)
    with pytest.raises(SchemaError, match="0600"):
        file_digest(path)
    path.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(SchemaError):
        file_digest(link)
    path.write_bytes(b"")
    with pytest.raises(SchemaError, match="为空"):
        file_digest(path)


def test_evidence_never_overwrites_previous_plan(tmp_path):
    path = tmp_path / "plan.json"
    target = DatabaseTarget(host="localhost", port=3306, database="synthetic")
    write_evidence(path, target)
    assert path.stat().st_mode & 0o777 == 0o600
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_evidence(path, target)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "name", ["application", "mysql", "sys", "a;DROP", "../archive", "A", "a" * 65]
)
def test_archive_target_is_explicit_and_distinct(name):
    with pytest.raises(SchemaError):
        _validate_archive_name(name, "application")


def _audit_signature(*, table_collation="utf8mb4_bin", action_collation="utf8mb4_bin"):
    return {
        "columns": [
            ("id", "BIGINT", False, True, None, None, None, None),
            (
                "action",
                "VARCHAR(80)",
                False,
                False,
                None,
                None,
                action_collation,
                None,
            ),
        ],
        "primary_key": ("id",),
        "indexes": (),
        "foreign_keys": (),
        "checks": (),
        "comment": "业务与安全审计",
        "engine": "InnoDB",
        "collation": table_collation,
    }


@pytest.mark.parametrize("table", ["audit_record", "access_role"])
def test_legacy_collation_window_is_narrow(table):
    wanted = _audit_signature()
    legacy = _audit_signature(
        table_collation="utf8mb4_0900_ai_ci",
        action_collation="utf8mb4_0900_ai_ci",
    )
    assert _legacy_collation_compatible(wanted, legacy)

    changed_index = legacy | {"indexes": ("ix_unexpected",)}
    assert not _legacy_collation_compatible(wanted, changed_index)

    changed_type = _audit_signature(
        table_collation="utf8mb4_0900_ai_ci",
        action_collation="utf8mb4_0900_ai_ci",
    )
    changed_type["columns"] = [
        *changed_type["columns"][:1],
        ("action", "VARCHAR(120)", False, False, None, None, "utf8mb4_0900_ai_ci", None),
    ]
    assert not _legacy_collation_compatible(wanted, changed_type)

    unknown_collation = _audit_signature(table_collation="utf8mb4_general_ci")
    assert not _legacy_collation_compatible(wanted, unknown_collation)
