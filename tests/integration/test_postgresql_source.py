"""真实外部PostgreSQL验证探针、驱动池、只读方言、参数与有界结果。"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import make_url

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.sql import SQLConnector
from agent_platform.adapters.pools.registry import Credential, PoolRegistry
from agent_platform.modules.connections.probe import probe_connection
from agent_platform.modules.connections.schemas import CredentialInput
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = pytest.mark.integration


@pytest.fixture
def source():
    value = os.environ.get("AGENT_PLATFORM_POSTGRES_TEST_URL")
    if not value:
        pytest.skip("需要明确隔离的AGENT_PLATFORM_POSTGRES_TEST_URL")
    url = make_url(value)
    snapshot = ConnectionSnapshot.model_validate(
        {
            "id": "postgresql-source",
            "revision": 1,
            "kind": "postgresql",
            "config": {
                "host": url.host or url.query.get("host"),
                "port": url.port or int(url.query.get("port", 5432)),
                "database": url.database or "postgres",
                "tls": False,
                "pool_size": 1,
                "max_overflow": 0,
            },
        }
    )
    return snapshot, CredentialInput(username=url.username or "", password=url.password or "")


class SourceCredentials:
    """只解析测试URL内明确指定的账号，不访问平台秘密表。"""

    def __init__(self, credential: CredentialInput):
        self.credential = credential

    async def resolve(self, connection, context):
        return Credential(
            generation="test", username=self.credential.username, password=self.credential.password
        )


async def test_postgresql_probe_query_types_binding_limits_and_failures(source):
    snapshot, credential = source
    assert (await probe_connection(snapshot, credential))["status"] == "PASSED"
    context = ExecutionContext(
        tenant_id="postgresql-test",
        actor_id="actor",
        run_id="run",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime.now(UTC),
        attempt_token="test",
    )
    pools = PoolRegistry(credentials=SourceCredentials(credential))
    try:
        connector = SQLConnector(pools)
        result = await connector.query(
            snapshot,
            QueryRequest(
                sql="SELECT CAST(:value AS integer) AS value, jsonb_build_object('ready', true) AS metadata",
                parameters={"value": 7},
            ),
            context,
        )
        assert result.value["rows"] == [{"value": 7, "metadata": {"ready": True}}]
        assert not result.truncated
        literal = await connector.query(snapshot, QueryRequest(
            sql="SELECT :value::integer AS value, ':unbound' AS marker",
            parameters={"value":9}), context)
        assert literal.value["rows"] == [{"value":9,"marker":":unbound"}]

        limited = await connector.query(
            snapshot,
            QueryRequest(sql="SELECT generate_series(1, 20) AS value", max_rows=3),
            context,
        )
        assert limited.truncated and len(limited.value["rows"]) == 3
        # 独立查询获得同样的只读事务，截断后不会把未消费游标交给下一次操作。
        readonly = await connector.query(
            snapshot,
            QueryRequest(sql="SELECT current_setting('transaction_read_only') AS readonly"),
            context,
        )
        assert readonly.value["rows"] == [{"readonly": "on"}]
        with pytest.raises(DomainError) as rejected:
            await connector.query(
                snapshot, QueryRequest(sql="SELECT * FROM table_that_does_not_exist"), context
            )
        assert rejected.value.code == "SQL_SOURCE_REJECTED"
        with pytest.raises(DomainError) as unsafe:
            await connector.query(
                snapshot, QueryRequest(sql="DELETE FROM table_that_does_not_exist"), context
            )
        assert unsafe.value.code == "SQL_NOT_READ_ONLY"
    finally:
        await pools.close()
