"""数字行身份和公开UUID的物理边界契约。"""

from uuid import UUID

import pytest
from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects import mysql

from agent_platform.bootstrap.database import Base, new_id
from agent_platform.bootstrap.identifiers import PublicUUID, parse_public_uid
from agent_platform.bootstrap.models import load_models


@pytest.mark.parametrize("value", ["", "7", "not-a-uuid", "' OR 1=1 --", "x" * 200])
def test_invalid_public_uid_is_a_safe_absent_resource(value: str) -> None:
    assert parse_public_uid(value) is None


def test_uuid_storage_roundtrip_is_binary_and_public_string() -> None:
    value = new_id()
    adapter = PublicUUID()
    encoded = adapter.process_bind_param(value, mysql.dialect())
    assert encoded == UUID(value).bytes and len(encoded) == 16
    assert adapter.process_result_value(encoded, mysql.dialect()) == value
    assert parse_public_uid(value.upper()) == value


def test_complete_identity_plan_and_chinese_comments() -> None:
    load_models()
    tables = list(Base.metadata.tables.values())
    assert len(tables) == 76
    assert sum(any(column.autoincrement is True for column in table.c) for table in tables) == 70
    assert all(len(table.primary_key.columns) == 1 for table in tables)
    assert sum("uid" in table.c for table in tables) == 47
    assert not any(table.foreign_keys for table in tables)
    assert sum("reference" in column.info for table in tables for column in table.c) == 129
    assert Base.metadata.tables["run_access_context"].c.run_id.autoincrement is False
    assert all(
        table.comment and table.dialect_options["mysql"]["charset"] == "utf8mb4" for table in tables
    )
    assert all(column.comment for table in tables for column in table.c)
    for table in tables:
        keys = [table.primary_key, *table.indexes]
        keys.extend(item for item in table.constraints if isinstance(item, UniqueConstraint))
        for column in table.c:
            if target := column.info.get("reference"):
                parent_table, parent_key = target.split(".")
                parent = Base.metadata.tables[parent_table].c[parent_key]
                assert parent.primary_key and parent.type.unsigned and column.type.unsigned
                assert any(key.columns.keys()[0] == column.name for key in keys)


@pytest.mark.parametrize(
    ("table_name", "business_key"),
    [
        ("access_role_permission", ("role_id", "permission_code")),
        ("identity_role", ("identity_id", "role_id")),
        ("role_delegation", ("grantor_role_id", "target_role_id")),
        ("application_policy_grant", ("application_id", "policy_id")),
        ("agent_model_request_usage", ("run_id", "call_index")),
    ],
)
def test_internal_row_id_preserves_business_uniqueness(
    table_name: str, business_key: tuple[str, str]
) -> None:
    load_models()
    table = Base.metadata.tables[table_name]
    assert tuple(table.primary_key.columns.keys()) == ("id",)
    assert table.c.id.autoincrement is True
    assert table.c.id.type.compile(dialect=mysql.dialect()) == "BIGINT UNSIGNED"
    assert all(not table.c[name].nullable for name in business_key)
    assert any(
        isinstance(constraint, UniqueConstraint) and tuple(constraint.columns.keys()) == business_key
        for constraint in table.constraints
    )
