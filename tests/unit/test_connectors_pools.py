"""连接器与池的授权边界、超时、排空和数据额度验证。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from agent_platform.adapters.connectors.base import FetchRequest
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.connectors.sql import validate_read_query
from agent_platform.adapters.pools.registry import (
    Credential,
    PoolOptions,
    PoolRegistry,
    PoolResource,
)
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import DomainError, ExecutionContext


def context(tenant: str = "a", workload: str = "rule.online") -> ExecutionContext:
    return ExecutionContext(
        tenant_id=tenant,
        actor_id="actor",
        run_id="run",
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        as_of_time=datetime.now(UTC),
        attempt_token="attempt",
        workload=workload,
    )


def connection(pool_timeout: float = 1) -> ConnectionSnapshot:
    return ConnectionSnapshot.model_validate(
        {
            "id": "source",
            "revision": 1,
            "kind": "http",
            "config": {
                "base_url": "https://source.test",
                "pool_size": 1,
                "pool_timeout_seconds": pool_timeout,
            },
        }
    )


class Credentials:
    """测试解析器记录调用，不绕过生产租户校验。"""

    def __init__(self) -> None:
        self.generation = "1"

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        return Credential(generation=self.generation, headers={"Authorization": "Bearer secret"})


class Factory:
    def __init__(self, handler=None) -> None:
        self.resources: list[PoolResource] = []
        self.handler = handler or (lambda request: httpx.Response(200, json={"count": 7}))

    async def create(self, connection: ConnectionSnapshot, credential: Credential) -> PoolResource:
        resource = PoolResource(
            client=httpx.AsyncClient(
                base_url=connection.config.base_url or "",
                headers=credential.headers,
                transport=httpx.MockTransport(self.handler),
            )
        )
        self.resources.append(resource)
        return resource


async def test_reuse_tenant_and_workload_isolation() -> None:
    factory = Factory()
    pools = PoolRegistry(Credentials(), factory=factory)
    async with pools.lease(connection(), context()) as first:
        async with pools.lease(connection(), context("b")) as second:
            assert first is not second
    async with pools.lease(connection(), context()) as same:
        assert same is first
    async with pools.lease(connection(), context(workload="agent.analysis")) as analysis:
        assert analysis is not first
    assert pools.metrics()["pools"] == 3
    await pools.close()
    assert all(resource.client.is_closed for resource in factory.resources)


async def test_rotation_drains_active_old_generation() -> None:
    credentials = Credentials()
    factory = Factory()
    pools = PoolRegistry(credentials, factory=factory)
    async with pools.lease(connection(), context()) as old:
        credentials.generation = "2"
        async with pools.lease(connection(), context()) as new:
            assert old is not new
            assert not old.client.is_closed
            assert pools.metrics()["capacity"] == 2
        assert not old.client.is_closed
    assert old.client.is_closed
    assert not new.client.is_closed
    await pools.close()


async def test_budget_timeout_and_cancel_return_leases() -> None:
    pools = PoolRegistry(
        Credentials(),
        options=PoolOptions(workload_connections={"rule.online": 1}),
        factory=Factory(),
    )
    source = connection(pool_timeout=0.02)
    async with pools.lease(source, context()):
        with pytest.raises(DomainError) as caught:
            async with pools.lease(source, context("b")):
                pytest.fail("不应越过连接预算")
        assert caught.value.code == "POOL_BUDGET_EXCEEDED"
        with pytest.raises(DomainError) as caught:
            async with pools.lease(source, context()):
                pytest.fail("不应超过池并发")
        assert caught.value.code == "POOL_TIMEOUT"
        assert pools.metrics()["leases"] == 1
    assert pools.metrics()["leases"] == 0
    await pools.close()


async def test_rotation_at_full_budget_reclaims_only_idle_old_generation() -> None:
    """轮换不突破总预算，旧租约归还后无需等待五分钟才能采用新凭据。"""
    credentials = Credentials()
    factory = Factory()
    pools = PoolRegistry(
        credentials,
        options=PoolOptions(workload_connections={"rule.online": 1}),
        factory=factory,
    )
    async with pools.lease(connection(), context()) as old:
        credentials.generation = "2"
        with pytest.raises(DomainError) as caught:
            async with pools.lease(connection(), context()):
                pytest.fail("旧租约未释放时不能突破额度")
        assert caught.value.code == "POOL_BUDGET_EXCEEDED"
        assert not old.client.is_closed
    async with pools.lease(connection(), context()) as new:
        assert old.client.is_closed
        assert new is not old
        assert pools.metrics()["capacity"] == 1
        assert pools.metrics()["pools"] == 1
    await pools.close()


async def test_other_event_loop_rejected() -> None:
    pools = PoolRegistry(Credentials(), factory=Factory())
    async with pools.lease(connection(), context()):
        pass

    async def foreign() -> None:
        with pytest.raises(DomainError) as caught:
            async with pools.lease(connection(), context()):
                pass
        assert caught.value.code == "POOL_OWNER_MISMATCH"

    await asyncio.to_thread(lambda: asyncio.run(foreign()))
    await pools.close()


async def test_same_revision_different_config_rejected() -> None:
    pools = PoolRegistry(Credentials(), factory=Factory())
    source = connection()
    async with pools.lease(source, context()):
        pass
    changed = source.model_copy(deep=True)
    changed.config.base_url = "https://different.test"
    with pytest.raises(DomainError) as caught:
        async with pools.lease(changed, context()):
            pass
    assert caught.value.code == "CONNECTION_REVISION_CONFLICT"
    await pools.close()


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM users",
        "SELECT 1; SELECT 2",
        "SELECT * FROM users FOR UPDATE",
        "SELECT * INTO OUTFILE '/tmp/leak' FROM users",
        "SELECT SLEEP(10)",
        "SELECT LOAD_FILE('/etc/passwd')",
        "UPDATE users SET id = 1",
    ],
)
def test_read_query_rejects_mutation_and_side_effects(sql: str) -> None:
    with pytest.raises(DomainError):
        validate_read_query(sql)


async def test_http_binding_authentication_and_no_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "https://other.test"})
        return httpx.Response(200, json={"count": 7})

    pools = PoolRegistry(Credentials(), factory=Factory(handler))
    connector = HTTPConnector(pools)
    operation = DataOperation(connection_ref="source", path="/activity")
    result = await connector.fetch(
        FetchRequest(connection=connection(), operation=operation, parameters={"subject": "a & b"}),
        context(),
    )
    assert result.value == {"count": 7}
    assert seen[0].url.params["subject"] == "a & b"
    assert seen[0].headers["authorization"] == "Bearer secret"
    operation.path = "/redirect"
    with pytest.raises(DomainError) as caught:
        await connector.fetch(
            FetchRequest(connection=connection(), operation=operation, parameters={}), context()
        )
    assert caught.value.code == "HTTP_REDIRECT_FORBIDDEN"
    assert len(seen) == 2
    await pools.close()


async def test_http_byte_limit_and_target_override() -> None:
    pools = PoolRegistry(Credentials(), factory=Factory())
    connector = HTTPConnector(pools)
    operation = DataOperation(connection_ref="source", path="/activity", max_bytes=2)
    with pytest.raises(DomainError) as caught:
        await connector.fetch(
            FetchRequest(connection=connection(), operation=operation, parameters={}), context()
        )
    assert caught.value.code == "RESULT_TOO_LARGE"
    operation.path = "//evil.test/path"
    with pytest.raises(DomainError) as caught:
        await connector.fetch(
            FetchRequest(connection=connection(), operation=operation, parameters={}), context()
        )
    assert caught.value.code == "INVALID_HTTP_PATH"
    await pools.close()


async def test_metrics_are_tenant_scoped() -> None:
    pools = PoolRegistry(Credentials(), factory=Factory())
    async with pools.lease(connection(), context("a")):
        async with pools.lease(connection(), context("b")):
            assert pools.metrics()["leases"] == 2
            assert pools.metrics(tenant_id="a", connection_id="source")["leases"] == 1
            assert pools.metrics(tenant_id="not-present")["capacity"] == 0
    await pools.close()


async def test_source_metrics_measure_wait_failure_cancel_and_redact_logs(caplog) -> None:
    """真实并发租约验证等待与源占用分别计时，异常不含进程日志中的秘密。"""
    import json
    import logging

    caplog.set_level(logging.INFO, logger="agent_platform.adapters.pools.metrics")
    pools = PoolRegistry(Credentials(), factory=Factory())
    pools.set_process_role("worker")
    entered, release = asyncio.Event(), asyncio.Event()

    async def holder() -> None:
        async with pools.lease(connection(), context()):
            entered.set()
            await release.wait()

    async def failure() -> None:
        async with pools.lease(connection(), context()):
            raise RuntimeError("sensitive-error-text")

    first = asyncio.create_task(holder())
    await entered.wait()
    second = asyncio.create_task(failure())
    await asyncio.sleep(0.01)
    snapshot = pools.snapshots("a", "source")[0]
    assert snapshot.source_active == 1 and snapshot.waiting == 1 and snapshot.leases == 2
    release.set()
    await first
    with pytest.raises(RuntimeError):
        await second
    entered.clear()
    release.clear()
    cancelled = asyncio.create_task(holder())
    await entered.wait()
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    snapshot = pools.snapshots("a", "source")[0]
    assert (
        snapshot.source_calls == 3
        and snapshot.source_errors == 1
        and snapshot.source_cancelled == 1
    )
    assert snapshot.source_active == snapshot.leases == snapshot.waiting == 0
    assert snapshot.source_seconds >= snapshot.source_max_seconds > 0
    assert snapshot.wait_seconds > 0
    await pools.close()
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "agent_platform.adapters.pools.metrics"
    ]
    final = json.loads(messages[-1])
    assert final["final"] and final["source_calls"] == 3
    assert final["process"]["role"] == "worker"
    assert final["tenant_id"] == "a" and final["connection_id"] == "source"
    assert all(
        "Bearer" not in line
        and "secret" not in line
        and "sensitive-error" not in line
        and "source.test" not in line
        for line in messages
    )


async def test_evicted_pool_emits_final_counters_without_unbounded_history(caplog) -> None:
    import json
    import logging

    caplog.set_level(logging.INFO, logger="agent_platform.adapters.pools.metrics")
    pools = PoolRegistry(Credentials(), options=PoolOptions(max_pools=1), factory=Factory())
    async with pools.lease(connection(), context("a")):
        pass
    async with pools.lease(connection(), context("b")):
        pass
    assert len(pools.snapshots()) == 1 and pools.snapshots()[0].tenant_id == "b"
    finals = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "agent_platform.adapters.pools.metrics"
    ]
    assert any(
        item["final"] and item["tenant_id"] == "a" and item["source_calls"] == 1 for item in finals
    )
    await pools.close()


def test_deployment_pool_budget_is_typed_and_environment_configurable(monkeypatch) -> None:
    from pydantic import ValidationError

    monkeypatch.setenv("AGENT_PLATFORM_POOL_MAX_POOLS", "2")
    monkeypatch.setenv("AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS", '{"rule.online":3,"agent.analysis":1}')
    monkeypatch.setenv("AGENT_PLATFORM_POOL_METRICS_INTERVAL_SECONDS", "7")
    options = PoolOptions()
    assert options.max_pools == 2 and options.workload_connections["agent.analysis"] == 1
    assert options.metrics_interval_seconds == 7
    monkeypatch.setenv("AGENT_PLATFORM_POOL_WORKLOAD_CONNECTIONS", '{"rule.online":0}')
    with pytest.raises(ValidationError):
        PoolOptions()


async def test_connection_api_metrics_explicitly_exclude_worker_and_other_tenants(
    monkeypatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from starlette.requests import Request

    from agent_platform.api.connections import router as connections
    from agent_platform.modules.identity.schemas import Actor, Permission

    pools = PoolRegistry(Credentials(), factory=Factory())
    async with pools.lease(connection(), context("a")):
        async with pools.lease(connection(), context("b")):
            monkeypatch.setattr(
                connections, "ConnectionService", lambda *args: SimpleNamespace(get=AsyncMock())
            )
            request = Request(
                {
                    "type": "http",
                    "app": SimpleNamespace(
                        state=SimpleNamespace(runtime=SimpleNamespace(pools=pools))
                    ),
                }
            )
            actor = Actor(
                internal_id=1,
                id="actor",
                tenant_id="a",
                username="tester",
                permissions=frozenset({Permission.CONNECTION_MANAGE}),
            )
            result = await connections.metrics("source", request, actor, None, None)
            assert (
                result["scope"] == "api_process_connection" and result["workers_included"] is False
            )
            assert result["metrics"]["leases"] == 1
            assert (
                len(result["pool_snapshots"]) == 1
                and result["pool_snapshots"][0]["tenant_id"] == "a"
            )
            assert result["collected_at"] and result["process"]["instance_id"]
    await pools.close()


async def test_full_registry_reuses_idle_matching_pool() -> None:
    """满额时连续借还同一来源不会淘汰它，冲突快照也不能替换已有池。"""
    factory = Factory()
    pools = PoolRegistry(Credentials(), PoolOptions(max_pools=1), factory)
    source = connection()
    for _ in range(5):
        async with pools.lease(source, context()) as resource:
            assert resource is factory.resources[0]
    changed = source.model_copy(deep=True)
    changed.config.base_url = "https://changed.test"
    with pytest.raises(DomainError, match="同一连接版本"):
        async with pools.lease(changed, context()):
            pytest.fail("同修订冲突配置仍应被拒绝")
    assert len(factory.resources) == 1 and not factory.resources[0].client.is_closed
    await pools.close()


class PausedFactory(Factory):
    """指定来源在工厂内等事件，便于观察建连时间内其他租约和预算。"""

    def __init__(self) -> None:
        super().__init__()
        self.creating = asyncio.Event()
        self.resume = asyncio.Event()
        self.slow_calls = 0

    async def create(self, connection: ConnectionSnapshot, credential: Credential) -> PoolResource:
        if connection.id == "slow":
            self.slow_calls += 1
            self.creating.set()
            await self.resume.wait()
        return await super().create(connection, credential)


async def test_pending_factory_is_shared_and_does_not_block_warm_source() -> None:
    factory = PausedFactory()
    pools = PoolRegistry(Credentials(), PoolOptions(max_pools=2), factory)
    slow = connection().model_copy(update={"id": "slow"})
    slow.config.pool_size = 3

    async def borrow(source: ConnectionSnapshot) -> PoolResource:
        async with pools.lease(source, context()) as resource:
            return resource

    async with pools.lease(connection(), context()) as warm:
        first = asyncio.create_task(borrow(slow))
        await asyncio.wait_for(factory.creating.wait(), timeout=2)
        second = asyncio.create_task(borrow(slow))
        cancelled = asyncio.create_task(borrow(slow))
        await asyncio.sleep(0)
        assert pools.metrics("a", "slow")["leases"] == 3
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        # 预留中的池尚无客户端，也必须占额度。
        with pytest.raises(DomainError) as error:
            await asyncio.wait_for(
                borrow(connection().model_copy(update={"id": "third"})), timeout=2
            )
        assert error.value.code == "POOL_BUDGET_EXCEEDED"
    try:
        async with asyncio.timeout(2):
            assert await borrow(connection()) is warm
        assert not first.done() and not second.done()
    finally:
        factory.resume.set()
        created, reused = await asyncio.gather(first, second)
        await pools.close()
    assert created is reused and factory.slow_calls == 1


@pytest.mark.parametrize("action", ["cancel", "drain", "close"])
async def test_pending_creation_cannot_leak_or_deliver_revoked_resource(action: str) -> None:
    factory = PausedFactory()
    pools = PoolRegistry(Credentials(), PoolOptions(max_pools=1), factory)
    slow = connection().model_copy(update={"id": "slow"})

    async def borrower() -> None:
        async with pools.lease(slow, context()):
            pytest.fail("已取消或已撤换的创建不能交付资源")

    task = asyncio.create_task(borrower())
    await asyncio.wait_for(factory.creating.wait(), timeout=2)
    if action == "cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        if action == "close":
            await pools.close()
        else:
            await pools.drain("a", "slow")
        factory.resume.set()
        with pytest.raises(DomainError) as error:
            await task
        assert error.value.code == "POOL_DRAINING"
    assert pools.metrics()["capacity"] == 0
    assert all(resource.client.is_closed for resource in factory.resources)
    if action != "close":
        async with pools.lease(connection(), context()):
            pass
        await pools.close()


async def test_closing_one_source_does_not_block_unrelated_pool() -> None:
    from unittest.mock import AsyncMock

    factory = Factory()
    pools = PoolRegistry(Credentials(), factory=factory)
    slow = connection().model_copy(update={"id": "slow"})
    async with pools.lease(slow, context()) as old:
        pass
    entered, resume = asyncio.Event(), asyncio.Event()
    close = old.close

    async def slow_close() -> None:
        entered.set()
        await resume.wait()
        await close()

    old.close = AsyncMock(side_effect=slow_close)
    draining = asyncio.create_task(pools.drain("a", "slow"))
    try:
        async with asyncio.timeout(2):
            await entered.wait()
            async with pools.lease(connection(), context()):
                assert pools.metrics()["capacity"] == 2
    finally:
        resume.set()
        await draining
        await pools.close()
    old.close.assert_awaited_once()


async def test_cancelled_holder_and_eviction_timeout_leave_closing_capacity_reserved() -> None:
    """慢关闭由注册表继续持有；调用方取消和下一次借用超时均不会提前释放额度。"""
    from unittest.mock import AsyncMock

    pools = PoolRegistry(Credentials(), PoolOptions(max_pools=1), Factory())
    entered, closing, finish_close = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        async with pools.lease(connection(), context()) as resource:
            close = resource.close

            async def wait_before_close() -> None:
                closing.set()
                await finish_close.wait()
                await close()

            resource.close = AsyncMock(side_effect=wait_before_close)
            entered.set()
            await asyncio.Event().wait()

    holder = asyncio.create_task(hold())
    await asyncio.wait_for(entered.wait(), timeout=2)
    await pools.drain("a", "source")
    holder.cancel()
    other = connection(pool_timeout=0.03).model_copy(update={"id": "other"})
    try:
        async with asyncio.timeout(2):
            with pytest.raises(asyncio.CancelledError):
                await holder
            await closing.wait()
            with pytest.raises(DomainError) as blocked:
                async with pools.lease(other, context()):
                    pytest.fail("尚在关闭的池不能被新池替换")
            assert blocked.value.code == "POOL_TIMEOUT"
            assert pools.metrics()["capacity"] == 1 and pools.metrics()["leases"] == 0
        finish_close.set()
        async with pools.lease(other, context()):
            assert pools.metrics()["pools"] == 1
    finally:
        finish_close.set()
        await pools.close()


async def test_full_registry_can_replace_idle_pool_using_same_workload_budget() -> None:
    """池数量和用途额度同时满时，仅在确有新 key 后淘汰可同时腾出额度的空闲池。"""
    factory = Factory()
    pools = PoolRegistry(
        Credentials(), PoolOptions(max_pools=1, workload_connections={"rule.online": 1}), factory
    )
    async with pools.lease(connection(), context()) as first:
        pass
    async with pools.lease(connection().model_copy(update={"id": "next"}), context()) as second:
        assert first.client.is_closed and first is not second
        assert pools.metrics()["capacity"] == 1
    await pools.close()


async def test_cancelled_shutdown_can_wait_again_without_starting_another_close() -> None:
    from unittest.mock import AsyncMock

    pools = PoolRegistry(Credentials(), factory=Factory())
    async with pools.lease(connection(), context()) as resource:
        pass
    closing, finish = asyncio.Event(), asyncio.Event()
    close = resource.close

    async def slow_close() -> None:
        closing.set()
        await finish.wait()
        await close()

    resource.close = AsyncMock(side_effect=slow_close)
    shutdown = asyncio.create_task(pools.close())
    await asyncio.wait_for(closing.wait(), timeout=2)
    shutdown.cancel()
    with pytest.raises(asyncio.CancelledError):
        await shutdown
    assert pools.metrics()["capacity"] == 1
    try:
        with pytest.raises(DomainError) as blocked:
            async with pools.lease(connection(), context()):
                pytest.fail("关闭开始后不得接受新租约")
        assert blocked.value.code == "POOL_CLOSED"
    finally:
        finish.set()
        await asyncio.wait_for(pools.close(), timeout=2)
    assert pools.metrics()["capacity"] == 0 and resource.client.is_closed
    resource.close.assert_awaited_once()
