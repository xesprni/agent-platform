"""分析型数据库协议契约测试；HTTP替身不代表真实厂商实例验收。"""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.clickhouse import ClickHouseConnector, read_clickhouse
from agent_platform.adapters.connectors.sql import validate_read_query
from agent_platform.adapters.pools.registry import (
    Credential,
    DefaultPoolFactory,
    PoolRegistry,
    PoolResource,
)
from agent_platform.modules.connections.probe import probe_connection
from agent_platform.modules.connections.schemas import CredentialInput
from agent_platform.modules.policies.data_operation_validation import validate_data_operation
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import DomainError, ExecutionContext


def source(kind="clickhouse", **config):
    return ConnectionSnapshot.model_validate({
        "id": "analytical", "revision": 1, "kind": kind,
        "config": {"host": "db.example.invalid", "port": 8443, "tls": False, **config},
    })


def payload(rows):
    return {"meta": [{"name": "ready", "type": "UInt64"}], "data": rows}


async def test_clickhouse_parameters_readonly_and_truncation():
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=payload([{"ready": 7}, {"ready": 8}]))
    async with httpx.AsyncClient(base_url="http://db", transport=httpx.MockTransport(handler)) as client:
        result = await read_clickhouse(client, source(database="events"), QueryRequest(
            sql="SELECT {value:UInt64} AS ready", parameters={"value": 7}, max_rows=1))
    assert result.value == {"columns": ["ready"], "rows": [{"ready": 7}]}
    assert result.columns[0].type == "UInt64" and result.truncated
    request = seen[0]
    assert request.url.params["param_value"] == "7"
    assert request.url.params["readonly"] == "1"
    assert request.url.params["database"] == "events"
    assert request.content.endswith(b"LIMIT 2 FORMAT JSON")
    assert b"{value: UInt64}" in request.content


@pytest.mark.parametrize("sql", [
    "DELETE FROM events", "SELECT 1; SELECT 2", "SELECT 1 SETTINGS readonly=0",
    "SELECT 1 FORMAT TSV", "SELECT * FROM url('http://example.invalid', CSV)",
    "SELECT :value", "SELECT * FROM {table:Identifier}",
])
def test_clickhouse_rejects_writes_external_sources_and_setting_overrides(sql):
    with pytest.raises(DomainError):
        validate_read_query(sql, dialect="clickhouse")


@pytest.mark.parametrize("params", [{}, {"value": []}, {"value": None}, {"value": float("inf")}])
async def test_clickhouse_invalid_parameters_do_not_send(params):
    def unexpected(request):
        pytest.fail("invalid values must fail before sending")
    async with httpx.AsyncClient(base_url="http://db", transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(DomainError) as failure:
            await read_clickhouse(client, source(), QueryRequest(
                sql="SELECT {value:String}", parameters=params))
        assert failure.value.code == "SQL_PARAMETER_MISMATCH"


@pytest.mark.parametrize("response,code", [
    (httpx.Response(403, text="private secret"), "SQL_SOURCE_REJECTED"),
    (httpx.Response(200, text='{"meta":[],"data":[]}\nprivate secret'), "SQL_SOURCE_ERROR"),
    (httpx.Response(200, json={"meta": [], "data": [], "exception": "private secret"}), "SQL_SOURCE_ERROR"),
    (httpx.Response(200, content=b"x" * 65537), "QUERY_RESPONSE_TOO_LARGE"),
])
async def test_clickhouse_failure_body_is_never_returned(response, code):
    async with httpx.AsyncClient(base_url="http://db", transport=httpx.MockTransport(lambda _: response)) as client:
        with pytest.raises(DomainError) as failure:
            await read_clickhouse(client, source(), QueryRequest(sql="SELECT 1", max_bytes=100))
        assert failure.value.code == code
        assert "private secret" not in str(failure.value)


async def test_clickhouse_factory_and_probe_use_database_query(monkeypatch):
    async def allow_test_host(host, port, *, allowlist=()):
        return ("203.0.113.10",)

    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.validate_resolved_host", allow_test_host
    )
    factory = DefaultPoolFactory()
    resource = await factory.create(source(tls=True), Credential(generation="3", username="reader", password="secret"))
    assert str(resource.client.base_url) == "https://203.0.113.10:8443"
    await resource.close()
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=payload([{"ready": 1}]))
    async def create(self, snapshot, credential, **kwargs):
        return PoolResource(client=httpx.AsyncClient(base_url="http://db", transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(DefaultPoolFactory, "create", create)
    assert (await probe_connection(source(), CredentialInput()))["status"] == "PASSED"
    assert b"SELECT 1 AS ready" in seen[0].content
    assert seen[0].url.params["readonly"] == "1"


async def test_clickhouse_registered_source_lease_observability_and_timeout():
    class Credentials:
        async def resolve(self, connection, context):
            return Credential(generation="1")
    class Factory:
        async def create(self, connection, credential):
            async def handler(request):
                await asyncio.sleep(0.1)
                return httpx.Response(200, json=payload([{"ready": 1}]))
            return PoolResource(client=httpx.AsyncClient(base_url="http://db", transport=httpx.MockTransport(handler)))
    pools = PoolRegistry(credentials=Credentials(), factory=Factory())
    context = ExecutionContext(tenant_id="test", actor_id="a", run_id="r", attempt_token="t",
        deadline=datetime.now(UTC) + timedelta(seconds=10), as_of_time=datetime.now(UTC))
    try:
        connector = ClickHouseConnector(pools)
        result = await connector.query(source(), QueryRequest(sql="SELECT 1 AS ready"), context)
        assert result.value["rows"] == [{"ready": 1}]
        with pytest.raises(DomainError) as failure:
            await connector.query(source(), QueryRequest(sql="SELECT 1", timeout_seconds=0.001), context)
        assert failure.value.code == "QUERY_TIMEOUT"
    finally:
        await pools.close()


async def test_starrocks_uses_mysql_autocommit_without_doris_version(monkeypatch):
    async def allow_test_host(host, port, *, allowlist=()):
        return ("203.0.113.10",)

    monkeypatch.setattr(
        "agent_platform.adapters.pools.registry.validate_resolved_host", allow_test_host
    )
    seen = {}
    def engine(url, **kwargs):
        seen.update(kwargs)
        seen["url"] = url
        return None
    monkeypatch.setattr("agent_platform.adapters.pools.registry.create_async_engine", engine)
    await DefaultPoolFactory().create(source("starrocks", port=9030), Credential(generation="1"))
    assert seen["url"].drivername == "mysql+asyncmy"
    assert seen["isolation_level"] == "AUTOCOMMIT"
    assert "async_creator" in seen
    validate_data_operation(DataOperation(connection_ref="db", query="SELECT :value", input_schema={}, output_schema={}), source("starrocks"))
    validate_data_operation(DataOperation(connection_ref="db", query="SELECT {value:UInt64}", input_schema={}, output_schema={}), source())
