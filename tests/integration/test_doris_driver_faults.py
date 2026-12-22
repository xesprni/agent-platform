"""真实 Doris 2.x/4.x 的探活、协议中断与轮换排空；只触碰本机随机只读 fixture。

复用真实 Doris 库/账号 fixture 和测试专属 TCP 故障代理，不用 MySQL 冒充。
代理只观察命令字节计数，不保存 SQL、认证内容或结果；不停止服务器。
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
from dataclasses import dataclass

import asyncmy
import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from test_connection_driver_faults import FaultProxy
from test_doris_connector import TestCredentials, execution_context
from test_doris_connector import doris as doris

from agent_platform.adapters.connectors.base import ConnectorResult, QueryRequest
from agent_platform.adapters.connectors.sql import DorisConnector
from agent_platform.adapters.pools.registry import Credential, PoolRegistry
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.shared.contracts import DomainError, ExecutionContext

pytestmark = [pytest.mark.integration, pytest.mark.doris]


class DorisFaultLimits:
    """仅测试用的协议和等待上限，禁止扩大为压测参数。"""

    COMMAND_PING = 14
    MAX_PACKET_BYTES = 65536
    EVENT_TIMEOUT_SECONDS = 3
    QUERY_TIMEOUT_SECONDS = 1
    TASK_TIMEOUT_SECONDS = 5
    DRAIN_TIMEOUT_SECONDS = 0.1


class CommandReader:
    """包装客户端读取，只计数 MySQL 包序号0的 COM_PING，不记录包正文。"""

    def __init__(self, reader: asyncio.StreamReader, proxy: ObservedFaultProxy) -> None:
        self.reader = reader
        self.proxy = proxy
        self.buffer = bytearray()

    async def read(self, size: int) -> bytes:
        chunk = await self.reader.read(size)
        self.buffer.extend(chunk)
        while len(self.buffer) >= 4:
            length = int.from_bytes(self.buffer[:3], "little")
            if length > DorisFaultLimits.MAX_PACKET_BYTES:
                raise ValueError("测试命令包超过有限协议预算")
            if len(self.buffer) < length + 4:
                break
            if (
                length > 0
                and self.buffer[3] == 0
                and self.buffer[4] == DorisFaultLimits.COMMAND_PING
            ):
                self.proxy.ping_commands += 1
            del self.buffer[: length + 4]
        return chunk


class ObservedFaultProxy(FaultProxy):
    """沿用现有双向透传/阻断/断线代理，仅补命令计数与连接数。"""

    def __init__(self, host: str, port: int) -> None:
        super().__init__(host, port)
        self.ping_commands = 0
        self.connections = 0

    async def accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        await super().accept(CommandReader(reader, self), writer)

    def block(self) -> None:
        """每次故障重新准备同步点，确保测的是当前响应。"""
        self.response.clear()
        self.release.clear()
        self.mode = "block"

    def restore(self) -> None:
        """只释放本代理等待中的响应，不更改源服务。"""
        self.mode = "pass"
        self.release.set()


class RotatingCredentials:
    """只读测试凭据的受控代次，密码在表示中隐藏。"""

    def __init__(self, credentials: TestCredentials) -> None:
        self.username = credentials.username
        self.password = SecretStr(credentials.password)
        self.generation = 1

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        return Credential(
            generation=str(self.generation),
            username=self.username,
            password=self.password.get_secret_value(),
        )


@dataclass(frozen=True, kw_only=True)
class DorisDriver:
    """单用例持有的真实驱动、来源与代理资源，fixture负责有界清理。"""

    connector: DorisConnector
    pools: PoolRegistry
    source: ConnectionSnapshot
    direct_source: ConnectionSnapshot
    context: ExecutionContext
    proxy: ObservedFaultProxy
    credentials: RotatingCredentials


@pytest.fixture(autouse=True)
def isolated_doris_endpoint() -> None:
    """在真实Doris fixture建立管理连接前拒绝非授权地址。"""
    configured = os.environ.get("AGENT_PLATFORM_TEST_DORIS_URL")
    if not configured:
        pytest.skip("需要显式 AGENT_PLATFORM_TEST_DORIS_URL，本专项仅允许127.0.0.1和明确端口")
    url = make_url(configured)
    assert url.host == "127.0.0.1" and url.port is not None, "本专项只允许明确授权的本机隔离Doris"


@pytest.fixture
async def doris_driver(doris):
    direct_source, original_credentials = doris
    assert direct_source.config.host == "127.0.0.1"
    assert direct_source.config.port is not None
    proxy = ObservedFaultProxy(direct_source.config.host, direct_source.config.port)
    server = await asyncio.start_server(proxy.accept, "127.0.0.1", 0)
    credentials = RotatingCredentials(original_credentials)
    pools = PoolRegistry(credentials)
    source = direct_source.model_copy(
        update={
            "config": direct_source.config.model_copy(
                update={
                    "port": server.sockets[0].getsockname()[1],
                    "pool_size": 1,
                    "pool_pre_ping": False,
                    "drain_timeout_seconds": DorisFaultLimits.DRAIN_TIMEOUT_SECONDS,
                }
            )
        }
    )
    try:
        yield DorisDriver(
            connector=DorisConnector(pools),
            pools=pools,
            source=source,
            direct_source=direct_source,
            context=execution_context(),
            proxy=proxy,
            credentials=credentials,
        )
    finally:
        proxy.restore()
        async with asyncio.timeout(DorisFaultLimits.TASK_TIMEOUT_SECONDS):
            await pools.close()
            server.close()
            await server.wait_closed()
            await proxy.close()


async def healthy(driver: DorisDriver, marker: int = 1) -> None:
    """真实小表查询强制经过FE/BE；固定响应同时排除协议串包。"""
    async with asyncio.timeout(DorisFaultLimits.TASK_TIMEOUT_SECONDS):
        result = await driver.connector.query(
            driver.source,
            QueryRequest(
                sql="SELECT event_id,amount FROM orders WHERE event_id=:id",
                parameters={"id": marker},
            ),
            driver.context,
        )
    amounts = {1: "123.45", 2: "999.00", 3: "10.00"}
    assert result.value["rows"] == [{"event_id": marker, "amount": amounts[marker]}]
    assert not result.truncated


async def blocked_query(driver: DorisDriver, *, timeout_seconds: float = 3) -> ConnectorResult:
    """固定受阻查询，供成功预热与故障发送复用同一 SQL/参数。"""
    return await driver.connector.query(
        driver.source,
        QueryRequest(
            sql="SELECT event_id FROM orders WHERE event_id=:id",
            parameters={"id": 2},
            timeout_seconds=timeout_seconds,
        ),
        driver.context,
    )


async def test_actual_doris_pre_ping_reuses_protocol_and_pool(doris_driver):
    driver = doris_driver
    source = driver.source.model_copy(
        update={"config": driver.source.config.model_copy(update={"pool_pre_ping": True})}
    )
    driver = DorisDriver(
        connector=driver.connector,
        pools=driver.pools,
        source=source,
        direct_source=driver.direct_source,
        context=driver.context,
        proxy=driver.proxy,
        credentials=driver.credentials,
    )
    await healthy(driver)
    connected = driver.proxy.connections
    pings = driver.proxy.ping_commands
    await healthy(driver, 2)
    assert driver.proxy.ping_commands > pings
    assert driver.proxy.connections == connected
    assert driver.pools.metrics()["leases"] == 0


async def test_actual_doris_timeout_discards_protocol_and_recovers(doris_driver):
    driver = doris_driver
    await healthy(driver)
    # 先执行与故障相同的查询，排除首次计划耗时；短预算只用于已建立连接的阻断。
    assert (await blocked_query(driver)).value["rows"] == [{"event_id": 2}]
    connected = driver.proxy.connections
    driver.proxy.block()
    task = asyncio.create_task(
        blocked_query(driver, timeout_seconds=DorisFaultLimits.QUERY_TIMEOUT_SECONDS)
    )
    try:
        await asyncio.wait_for(driver.proxy.response.wait(), DorisFaultLimits.EVENT_TIMEOUT_SECONDS)
        with pytest.raises(DomainError) as timeout:
            await asyncio.wait_for(task, DorisFaultLimits.TASK_TIMEOUT_SECONDS)
        assert timeout.value.code == "QUERY_TIMEOUT"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        driver.proxy.restore()
    await healthy(driver, 3)
    assert driver.proxy.connections > connected
    assert driver.pools.metrics()["leases"] == 0


async def test_actual_doris_cancel_and_disconnect_each_recover(doris_driver):
    driver = doris_driver
    await healthy(driver)
    driver.proxy.block()
    task = asyncio.create_task(blocked_query(driver))
    try:
        await asyncio.wait_for(driver.proxy.response.wait(), DorisFaultLimits.EVENT_TIMEOUT_SECONDS)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, DorisFaultLimits.TASK_TIMEOUT_SECONDS)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        driver.proxy.restore()
    await healthy(driver, 3)
    assert driver.pools.metrics()["leases"] == 0
    driver.proxy.mode = "disconnect"
    try:
        with pytest.raises(DomainError) as disconnected:
            await asyncio.wait_for(blocked_query(driver), DorisFaultLimits.TASK_TIMEOUT_SECONDS)
        assert disconnected.value.code == "SOURCE_UNAVAILABLE"
        assert "orders" not in str(disconnected.value)
    finally:
        driver.proxy.restore()
    await healthy(driver, 1)
    assert driver.pools.metrics()["leases"] == 0


async def rotate_fixture_password(credentials: RotatingCredentials) -> None:
    """只改当前随机fixture账号；Doris管理DDL不用于平台业务库，密码不进入输出。"""
    assert re.fullmatch(r"reader_[0-9a-f]{16}", credentials.username)
    url = make_url(os.environ["AGENT_PLATFORM_TEST_DORIS_URL"])
    assert url.host == "127.0.0.1" and url.port is not None
    new_password = SecretStr(secrets.token_hex(24))
    async with asyncio.timeout(DorisFaultLimits.TASK_TIMEOUT_SECONDS):
        admin = await asyncmy.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password or "",
            autocommit=True,
        )
        try:
            async with admin.cursor() as cursor:
                # 标识符与密码仅由测试生成的十六进制组成；源端改密不碰其他用户。
                await cursor.execute(
                    f"SET PASSWORD FOR '{credentials.username}' = PASSWORD('{new_password.get_secret_value()}')"
                )
        finally:
            await admin.ensure_closed()
    credentials.password = new_password
    credentials.generation += 1


async def test_actual_doris_credential_rotation_drains_old_io_and_recovers(doris_driver):
    driver = doris_driver
    await healthy(driver)
    original_instance = driver.pools.snapshots()[0].pool_instance_id
    independent_pools = PoolRegistry(driver.credentials)
    independent = DorisConnector(independent_pools)
    driver.proxy.block()
    old_query = asyncio.create_task(blocked_query(driver))
    try:
        await asyncio.wait_for(driver.proxy.response.wait(), DorisFaultLimits.EVENT_TIMEOUT_SECONDS)
        await rotate_fixture_password(driver.credentials)
        # 已阻断的旧响应仍等release；新握手正常放行，以新代次触发旧池有界排空。
        driver.proxy.mode = "pass"
        await healthy(driver, 3)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(old_query, DorisFaultLimits.TASK_TIMEOUT_SECONDS)
        snapshots = driver.pools.snapshots()
        assert len(snapshots) == 1
        assert snapshots[0].pool_instance_id != original_instance
        assert not snapshots[0].draining
        assert snapshots[0].leases == 0
        # 同一只读账号经独立直连池继续可用，不影响服务器或其他池。
        async with asyncio.timeout(DorisFaultLimits.TASK_TIMEOUT_SECONDS):
            unaffected = await independent.query(
                driver.direct_source,
                QueryRequest(
                    sql="SELECT event_id FROM orders WHERE event_id=:id", parameters={"id": 1}
                ),
                driver.context,
            )
        assert unaffected.value["rows"] == [{"event_id": 1}]
        assert independent_pools.metrics()["leases"] == 0
    finally:
        old_query.cancel()
        await asyncio.gather(old_query, return_exceptions=True)
        driver.proxy.restore()
        async with asyncio.timeout(DorisFaultLimits.TASK_TIMEOUT_SECONDS):
            await independent_pools.close()
