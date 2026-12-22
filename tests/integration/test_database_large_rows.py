"""在专属MySQL随机账号源验证超过旧行数上限，字节预算仍实际生效。"""

from datetime import UTC, datetime, timedelta

import pytest
from database_execution_fixtures import account_source as account_source

from agent_platform.adapters.connectors.execution import SqlExecutionRequest
from agent_platform.adapters.connectors.sql import SQLConnector
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.shared.contracts import ExecutionContext

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("account_source", ["sql"], indirect=True)
async def test_real_mysql_above_old_row_limits_and_byte_budget(account_source):
    source, writer, _ = account_source
    pools = PoolRegistry(writer)
    connector = SQLConnector(pools)
    context = ExecutionContext(tenant_id="isolated-execute", actor_id="writer",
                               run_id="large-rows-test", attempt_token="test",
                               workload="agent.analysis", as_of_time=datetime.now(UTC),
                               deadline=datetime.now(UTC) + timedelta(seconds=90))
    # 只读派生表生成测试结果，不改平台业务表，不需要在源创建大量记录。
    sql = """WITH digits AS (
        SELECT 0 AS n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
        UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7
        UNION ALL SELECT 8 UNION ALL SELECT 9)
        SELECT a.n + b.n*10 + c.n*100 + d.n*1000 + e.n*10000 AS n
        FROM digits a CROSS JOIN digits b CROSS JOIN digits c
        CROSS JOIN digits d CROSS JOIN digits e LIMIT 20001"""
    try:
        result = await connector.execute(source, SqlExecutionRequest(sql=sql, max_rows=20001), context)
        assert len(result.rows) == 20001
        assert not result.truncated
        capped = await connector.execute(
            source, SqlExecutionRequest(sql=sql, max_rows=20001, max_bytes=1024), context)
        assert 0 < len(capped.rows) < 1000
        assert capped.truncated
    finally:
        await pools.close()
