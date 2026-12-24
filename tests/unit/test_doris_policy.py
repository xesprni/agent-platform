"""Doris AST 授权回归：嵌套资源、列投影、导出与非只读语法。"""
import pytest

from agent_platform.modules.connections.doris_sql import DorisSQLPolicy
from agent_platform.shared.contracts import DomainError


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders", "SELECT * FROM orders; SELECT 1", "SELECT * FROM orders INTO OUTFILE '/tmp/export'",
    "SELECT /*+ SET_VAR(query_timeout=99999) */ amount FROM orders", "SELECT sleep(10)",
    "SELECT * FROM s3('uri'='s3://private')", "SELECT custom_udf(amount) FROM orders",
    "SELECT @secret", "SELECT amount FROM orders FOR UPDATE",
    "SELECT amount FROM other.orders", "SELECT amount FROM external.review.orders",
    "SELECT (SELECT secret FROM forbidden) FROM orders", "SELECT secret FROM orders",
    "WITH hidden AS (SELECT * FROM forbidden) SELECT * FROM hidden", "SELECT * FROM orders UNION SELECT * FROM forbidden",
])
def test_rejects_unsafe_or_unauthorized_ast(sql: str) -> None:
    with pytest.raises(DomainError):
        DorisSQLPolicy().validate(sql, "review", {"orders": ["user_id", "amount"]})


def test_star_expands_only_authorized_columns_and_keeps_bound_values() -> None:
    sql = DorisSQLPolicy().validate("SELECT * FROM orders WHERE user_id=:subject_id", "review", {"orders": ["user_id", "amount"]})
    assert "*" not in sql and "`review`.`orders`" in sql and ":subject_id" in sql
    assert "secret" not in sql


def test_readonly_cte_and_aggregate_are_supported() -> None:
    sql = DorisSQLPolicy().validate("WITH x AS (SELECT amount FROM orders) SELECT SUM(amount) AS total FROM x", "review", {"orders": ["amount"]})
    assert "SUM" in sql and "WITH" in sql
