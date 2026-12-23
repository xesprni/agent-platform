"""来源连接预算、独立请求并发、有界排空和真实工厂配置映射。"""

import asyncio

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from test_connectors_pools import Credentials, Factory, connection, context

from agent_platform.adapters.connectors.sql import SQLFailurePolicy
from agent_platform.adapters.pools.registry import (
    Credential,
    DefaultPoolFactory,
    PoolOptions,
    PoolRegistry,
)
from agent_platform.modules.policies.schemas import ConnectionConfig, ConnectionSnapshot
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import PinnedHTTPTransport


async def test_factory_maps_actual_http_and_sql_options(
    monkeypatch: pytest.MonkeyPatch, offline_endpoint_ip: str
) -> None:
    http = connection()
    http.config.http_max_connections = 7
    http.config.http_max_keepalive_connections = 3
    http.config.keepalive_expiry_seconds = 19
    http.config.write_timeout_seconds = 2
    # HTTP 池在首次交付租约前才解析、校验并固定目标，单独构造工厂资源尚未完成这一步。
    pools = PoolRegistry(Credentials(), factory=DefaultPoolFactory(allowed_hosts=("source.test",)))
    try:
        async with pools.lease(http, context()) as resource:
            assert resource.client is not None
            assert isinstance(resource.client._transport, PinnedHTTPTransport)
            assert resource.client._transport is resource.http_transport
            assert resource.client._transport.pins["source.test"] == (offline_endpoint_ip,)
            assert resource.client.timeout.write == 2
            assert resource.client.timeout.read == http.config.read_timeout_seconds
            transport_pool = resource.client._transport._pool
            assert transport_pool._max_connections == 7
            assert transport_pool._max_keepalive_connections == 3
            assert transport_pool._keepalive_expiry == 19
    finally:
        await pools.close()
    from agent_platform.adapters.pools import registry

    original = registry.create_async_engine
    captured = {}

    def create(*args, **kwargs):
        captured.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(registry, "create_async_engine", create)
    sql = ConnectionSnapshot(
        id="sql",
        revision=1,
        kind="sql",
        config=ConnectionConfig(
            host="10.0.0.10", database="test", pool_pre_ping=False, read_timeout_seconds=9
        ),
    )
    resource = await DefaultPoolFactory().create(sql, Credential(generation="1"))
    try:
        assert captured["pool_pre_ping"] is False
        assert captured["connect_args"]["read_timeout"] == 9
    finally:
        await resource.close()


async def test_source_request_gate_spans_revision_and_workload():
    pools = PoolRegistry(Credentials(), factory=Factory())
    source = connection(pool_timeout=0.03)
    source.config.pool_size = 2
    source.config.source_max_concurrency = 1
    newer = source.model_copy(update={"revision": 2}, deep=True)
    try:
        async with pools.lease(source, context()):
            for candidate, workload in [(newer, "rule.online"), (newer, "agent.analysis")]:
                with pytest.raises(DomainError) as failure:
                    async with pools.lease(candidate, context(workload=workload)):
                        pytest.fail("第二修订或用途不得绕过来源并发")
                assert failure.value.code == "POOL_TIMEOUT"
            assert pools.metrics()["source_active"] == 1
        async with pools.lease(newer, context()):
            assert pools.metrics()["source_active"] == 1
    finally:
        await pools.close()


async def test_source_capacity_spans_workloads_and_old_revision():
    pools = PoolRegistry(Credentials(), factory=Factory())
    source = connection()
    source.config.source_max_connections = 1
    try:
        async with pools.lease(source, context()):
            newer = source.model_copy(update={"revision": 2}, deep=True)
            with pytest.raises(DomainError) as failure:
                async with pools.lease(newer, context(workload="agent.analysis")):
                    pytest.fail("不同用途不能绕过来源总连接数")
            assert failure.value.code == "SOURCE_POOL_BUDGET_EXCEEDED"
            assert pools.metrics()["capacity"] == 1
    finally:
        await pools.close()


async def test_source_budget_does_not_bypass_workload_budget():
    pools = PoolRegistry(
        Credentials(),
        factory=Factory(),
        options=PoolOptions(workload_connections={"rule.online": 1}),
    )
    source = connection()
    source.config.pool_size = 2
    try:
        with pytest.raises(DomainError) as failure:
            async with pools.lease(source, context()):
                pytest.fail("来源额度充足仍须遵守用途额度")
        assert failure.value.code == "POOL_BUDGET_EXCEEDED"
    finally:
        await pools.close()


async def test_rotation_drain_deadline_cancels_only_holders():
    credentials, factory = Credentials(), Factory()
    pools = PoolRegistry(credentials, factory=factory)
    source = connection()
    source.config.drain_timeout_seconds = 0.03
    started = asyncio.Event()

    async def hold():
        async with pools.lease(source, context()):
            started.set()
            await asyncio.Event().wait()

    holder = asyncio.create_task(hold())
    unrelated = asyncio.create_task(asyncio.Event().wait())
    try:
        await started.wait()
        credentials.generation = "2"
        newer = source.model_copy(update={"revision": 2}, deep=True)
        async with pools.lease(newer, context(workload="agent.analysis")):
            pass
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(holder, 1)
        assert not unrelated.done()
        assert factory.resources[0].client.is_closed
        assert pools.metrics()["capacity"] == 1
        assert pools.metrics()["leases"] == 0
    finally:
        unrelated.cancel()
        await asyncio.gather(unrelated, return_exceptions=True)
        await pools.close()


@pytest.mark.parametrize(
    "code,expected",
    [
        (1045, "SQL_SOURCE_REJECTED"),
        (1064, "SQL_SOURCE_REJECTED"),
        (1146, "SQL_SOURCE_REJECTED"),
        (1213, "SOURCE_UNAVAILABLE"),
        (1205, "SOURCE_UNAVAILABLE"),
        (2013, "SOURCE_UNAVAILABLE"),
        (2006, "SOURCE_UNAVAILABLE"),
        (9999, "SQL_SOURCE_ERROR"),
    ],
)
def test_sql_errors_use_driver_codes_not_exception_message(code, expected):
    error = OperationalError("sensitive SQL", {}, Exception(code, "SOURCE_UNAVAILABLE secret"))
    assert SQLFailurePolicy.classify(error) == expected
    assert SQLFailurePolicy.classify(SQLAlchemyError("2013 connection lost")) == "SQL_SOURCE_ERROR"
    assert (
        SQLFailurePolicy.classify(ProgrammingError("", {}, Exception("2013"))) == "SQL_SOURCE_ERROR"
    )


def test_invalid_http_keepalive_and_source_capacity_are_rejected():
    with pytest.raises(ValidationError):
        ConnectionConfig(http_max_connections=2, http_max_keepalive_connections=3)
    with pytest.raises(ValidationError):
        ConnectionSnapshot(
            id="source",
            revision=1,
            kind="http",
            config=ConnectionConfig(
                base_url="https://test.example", pool_size=5, source_max_connections=2
            ),
        )


async def test_idle_historical_revision_can_be_rebuilt_without_exceeding_source_budget():
    factory = Factory()
    pools = PoolRegistry(Credentials(), factory=factory)
    source = connection()
    source.config.source_max_connections = 1
    newer = source.model_copy(update={"revision": 2}, deep=True)
    try:
        async with pools.lease(source, context()):
            pass
        async with pools.lease(newer, context()):
            assert factory.resources[0].client.is_closed
            assert pools.metrics()["capacity"] == 1
        async with pools.lease(source, context()):
            assert factory.resources[1].client.is_closed
            assert pools.metrics()["capacity"] == 1
    finally:
        await pools.close()
