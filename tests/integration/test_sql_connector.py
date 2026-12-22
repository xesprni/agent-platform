"""真实 MySQL 协议、参数绑定、Decimal/时间及有界流式结果验证。"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import make_url

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.execution import SqlExecutionFailure, SqlExecutionRequest
from agent_platform.adapters.connectors.sql import (
    DorisConnector,
    SQLConnector,
    TableDescriptionRequest,
    TableListRequest,
)
from agent_platform.adapters.pools.registry import Credential, PoolRegistry
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


class EnvironmentCredentials:
    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        url = make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"])
        return Credential(generation="1", username=url.username, password=url.password)


def source() -> ConnectionSnapshot:
    if not os.environ.get("AGENT_PLATFORM_TEST_DATABASE_URL"):
        pytest.skip("需要显式 AGENT_PLATFORM_TEST_DATABASE_URL 真 MySQL 测试连接")
    url = make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"])
    return ConnectionSnapshot.model_validate(
        {
            "id": "integration",
            "revision": 1,
            "kind": "sql",
            "config": {
                "host": url.host,
                "port": url.port or 3306,
                "database": url.database,
                "tls": False,
                "pool_size": 2,
            },
        }
    )


def context() -> ExecutionContext:
    return ExecutionContext(
        tenant_id="integration",
        actor_id="test",
        run_id="test",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime.now(UTC),
        attempt_token="test",
    )


async def test_real_mysql_bound_parameters_types_and_limits() -> None:
    connection = source()
    pools = PoolRegistry(EnvironmentCredentials())
    connector = SQLConnector(pools)
    try:
        result = await connector.query(
            connection,
            QueryRequest(
                sql="SELECT :value AS value, CAST('123.45' AS DECIMAL(10,2)) AS amount, CAST('2026-10-23' AS DATE) AS date_value",
                parameters={"value": "x'; DROP TABLE example; --"},
            ),
            context(),
        )
        assert result.value["rows"] == [
            {"value": "x'; DROP TABLE example; --", "amount": "123.45", "date_value": "2026-10-23"}
        ]
        truncated = await connector.query(
            connection,
            QueryRequest(
                sql="SELECT 1 AS n UNION ALL SELECT 2 AS n UNION ALL SELECT 3 AS n", max_rows=2
            ),
            context(),
        )
        assert truncated.truncated
        assert len(truncated.value["rows"]) == 2
        bounded = await connector.query(
            connection,
            QueryRequest(sql="SELECT REPEAT('x',1000) AS value", max_bytes=100),
            context(),
        )
        assert bounded.truncated
        assert bounded.value["rows"] == []
        assert pools.metrics()["leases"] == 0
        assert pools.metrics()["pools"] == 1
        measured = pools.snapshots()[0]
        assert measured.source_calls == 3 and measured.source_seconds > 0
        assert measured.driver_checked_out == 0 and measured.driver_idle == 1
    finally:
        await pools.close()


async def test_metadata_contract_against_mysql_not_doris_claim() -> None:
    connection = source()
    pools = PoolRegistry(EnvironmentCredentials())
    connector = DorisConnector(pools)
    try:
        tables = await connector.list_tables(
            connection, TableListRequest(database="information_schema", limit=2), context()
        )
        assert len(tables.value["rows"]) == 2
        columns = await connector.describe_table(
            connection,
            TableDescriptionRequest(database="information_schema", table="TABLES"),
            context(),
        )
        assert any(row["column_name"] == "TABLE_NAME" for row in columns.value["rows"])
        with pytest.raises(DomainError) as caught:
            await connector.query(
                connection, QueryRequest(sql="SELECT :expected", parameters={"wrong": 1}), context()
            )
        assert caught.value.code == "SQL_PARAMETER_MISMATCH"
    finally:
        await pools.close()


async def test_unlimited_parent_keeps_source_query_timeout_and_releases_pool() -> None:
    """Agent父期限可为空，源端单次查询仍有自己的有限预算与取消清理。"""
    connection = source()
    pools = PoolRegistry(EnvironmentCredentials())
    connector = SQLConnector(pools)
    unlimited = replace(context(), deadline=None)
    try:
        assert (
            await connector.query(connection, QueryRequest(sql="SELECT 1 AS n"), unlimited)
        ).value["rows"] == [{"n": 1}]
        with pytest.raises(SqlExecutionFailure) as expired:
            await connector.execute(
                connection,
                SqlExecutionRequest(sql="SELECT SLEEP(0.2) AS waited", timeout_seconds=0.05),
                unlimited,
            )
        assert expired.value.code == "DATABASE_OUTCOME_UNKNOWN"
        assert expired.value.unknown is True
        assert pools.metrics()["leases"] == 0
        # 超时连接不复用；后续合法新查询仍能成功，未重发原SQL。
        assert (
            await connector.query(connection, QueryRequest(sql="SELECT 2 AS n"), unlimited)
        ).value["rows"] == [{"n": 2}]
    finally:
        await pools.close()
