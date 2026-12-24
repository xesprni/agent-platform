"""真实 Doris FE/BE 的连接器和 Agent 数据服务闭环；不以 MySQL 模拟 Doris。

仅显式设置 AGENT_PLATFORM_TEST_DORIS_URL 才运行。外部 Doris 初始化 DDL 属于独立测试数据源，
平台身份、连接、授权、run 和证据始终通过 ORM/公开服务读写。
"""

# ruff: noqa: E402
from __future__ import annotations

import asyncio
import os
import secrets
import sys
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncmy
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select
from sqlalchemy.engine import make_url
from test_core import bundle as current_policy_fixture

# 验收工具不进入 wheel；单独运行本 fixture 时与工具单元测试使用相同根路径。
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_platform.adapters.connectors.base import QueryRequest
from agent_platform.adapters.connectors.sql import (
    DorisConnector,
    TableDescriptionRequest,
    TableListRequest,
)
from agent_platform.adapters.pools.registry import Credential, PoolRegistry
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.connections.data_query import DataQueryService
from agent_platform.modules.connections.doris_authorization import DorisAuthorizer
from agent_platform.modules.connections.doris_schemas import (
    DescribeDorisTableQuery,
    DorisBinding,
    DorisGrantCommand,
    DorisQueryCommand,
    DorisToolContext,
    ListDorisTablesQuery,
)
from agent_platform.modules.connections.schemas import CreateConnectionCommand, CredentialInput
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.modules.runs.models import RunSnapshot
from agent_platform.modules.runs.schemas import CompleteRunCommand, GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.shared.contracts import DomainError, ExecutionContext
from tools.database_versions import DatabaseVersionLimits, verify_doris_server

pytestmark = pytest.mark.integration


class TestCredentials:
    """测试专属只读账号；依赖注入，不把凭据放入业务连接快照。"""

    __test__ = False

    def __init__(self, username: str, password: str) -> None:
        self.username, self.password = username, password

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        return Credential(generation="1", username=self.username, password=self.password)


@pytest.fixture
async def doris() -> AsyncIterator[tuple[ConnectionSnapshot, TestCredentials]]:
    """核对实际 FE/BE 后才建立随机源；版本不符时不发送任何测试 DDL。"""
    if not os.environ.get("AGENT_PLATFORM_TEST_DORIS_URL"):
        pytest.skip("需要显式指定独立真实 Doris 测试服务 AGENT_PLATFORM_TEST_DORIS_URL")
    url = make_url(os.environ["AGENT_PLATFORM_TEST_DORIS_URL"])
    admin = await asyncmy.connect(
        host=url.host,
        port=url.port or 9030,
        user=url.username,
        password=url.password or "",
        autocommit=True,
    )
    expected = os.environ.get(DatabaseVersionLimits.DORIS_EXPECTED_ENV)
    try:
        async with asyncio.timeout(DatabaseVersionLimits.CHECK_TIMEOUT_SECONDS):
            verified = await verify_doris_server(admin, expected)
    except BaseException:
        await admin.ensure_closed()
        raise
    suffix = secrets.token_hex(8)
    database_name, username, password = (
        f"platform_test_{suffix}",
        f"reader_{suffix}",
        secrets.token_hex(24),
    )
    try:
        async with admin.cursor() as cursor:
            # 标识符全部由固定前缀和随机十六进制生成；仅操作本 fixture 的外部源。
            await cursor.execute(f"CREATE DATABASE `{database_name}`")
            await cursor.execute(
                f"CREATE TABLE `{database_name}`.orders (event_id BIGINT, amount DECIMAL(12,2), note VARCHAR(200), event_time DATETIME) DUPLICATE KEY(event_id) DISTRIBUTED BY HASH(event_id) BUCKETS 1 PROPERTIES ('replication_num'='1')"
            )
            await cursor.execute(
                f"INSERT INTO `{database_name}`.orders VALUES (1,123.45,'normal','2026-10-23 08:00:00'),(2,999.00,'review','2026-10-23 09:00:00'),(3,10.00,'中文决策🙂','2026-10-23 10:00:00')"
            )
            await cursor.execute(f"CREATE USER '{username}' IDENTIFIED BY '{password}'")
            await cursor.execute(f"GRANT SELECT_PRIV ON `{database_name}`.* TO '{username}'")
        connection = ConnectionSnapshot.model_validate(
            {
                "id": "doris-test",
                "revision": 1,
                "kind": "doris",
                "config": {
                    "host": url.host,
                    "port": url.port or 9030,
                    "database": database_name,
                    "tls": False,
                    "pool_size": 2,
                    "max_overflow": 0,
                    **(
                        {"doris_version": verified.frontends[0].major}
                        if expected is not None
                        else {}
                    ),
                },
            }
        )
        yield connection, TestCredentials(username, password)
    finally:
        async with admin.cursor() as cursor:
            await cursor.execute(f"DROP USER IF EXISTS '{username}'")
            await cursor.execute(f"DROP DATABASE IF EXISTS `{database_name}`")
        await admin.ensure_closed()


def execution_context() -> ExecutionContext:
    return ExecutionContext(
        tenant_id="doris-test",
        actor_id="reader",
        run_id="test",
        attempt_token="test",
        workload="agent.analysis",
        deadline=datetime.now(UTC) + timedelta(seconds=60),
        as_of_time=datetime.now(UTC),
        permissions=frozenset({Permission.DATA_READ}),
    )


async def test_actual_doris_metadata_binding_limits_and_readonly_account(doris) -> None:
    connection, credentials = doris
    pools = PoolRegistry(credentials)
    connector, context = DorisConnector(pools), execution_context()
    try:
        tables = await connector.list_tables(
            connection, TableListRequest(database=connection.config.database), context
        )
        assert {row["table_name"] for row in tables.value["rows"]} == {"orders"}
        columns = await connector.describe_table(
            connection,
            TableDescriptionRequest(database=connection.config.database, table="orders"),
            context,
        )
        assert {row["column_name"] for row in columns.value["rows"]} == {
            "event_id",
            "amount",
            "note",
            "event_time",
        }
        result = await connector.query(
            connection,
            QueryRequest(
                sql="SELECT amount,event_time FROM orders WHERE event_id=:id", parameters={"id": 1}
            ),
            context,
        )
        assert result.value["rows"] == [{"amount": "123.45", "event_time": "2026-10-23T08:00:00"}]
        unicode_result = await connector.query(
            connection,
            QueryRequest(sql="SELECT note FROM orders WHERE event_id=:id", parameters={"id": 3}),
            context,
        )
        assert unicode_result.value["rows"] == [{"note": "中文决策🙂"}]
        injection = await connector.query(
            connection,
            QueryRequest(
                sql="SELECT event_id FROM orders WHERE note=:note",
                parameters={"note": "normal' OR 1=1 --"},
            ),
            context,
        )
        assert injection.value["rows"] == []
        limited = await connector.query(
            connection,
            QueryRequest(sql="SELECT event_id FROM orders ORDER BY event_id", max_rows=2),
            context,
        )
        assert limited.truncated and len(limited.value["rows"]) == 2
        bounded = await connector.query(
            connection,
            QueryRequest(sql="SELECT repeat(note,1000) AS note FROM orders", max_bytes=100),
            context,
        )
        assert bounded.truncated and bounded.value["rows"] == []
        with pytest.raises(DomainError) as rejected:
            await connector.query(connection, QueryRequest(sql="DELETE FROM orders"), context)
        assert rejected.value.code == "SQL_NOT_READ_ONLY"
        # 绕过应用只读检查直接向独立外部源尝试写入，证明源端账号也是只读。
        reader = await asyncmy.connect(
            host=connection.config.host,
            port=connection.config.port,
            user=credentials.username,
            password=credentials.password,
            db=connection.config.database,
            autocommit=True,
        )
        try:
            async with reader.cursor() as cursor:
                with pytest.raises(asyncmy.errors.OperationalError):
                    await cursor.execute(
                        "INSERT INTO orders VALUES (4,1.00,'forbidden','2026-10-23 11:00:00')"
                    )
        finally:
            await reader.ensure_closed()
        assert pools.metrics()["leases"] == 0
    finally:
        await pools.close()


async def test_actual_doris_service_live_grant_and_persisted_evidence(doris) -> None:
    source, credentials = doris
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    try:
        actor = await persisted_actor(
            database,
            ActorFixtureOptions(
                tenant_id=f"doris-{new_id()}",
                username="doris-integration",
                kind="service",
                permissions=frozenset(item.value for item in Permission),
            ),
        )
        async with database.sessions() as session:
            saved = await ConnectionService(session, settings).create(
                CreateConnectionCommand(
                    name="真实 Doris",
                    kind="doris",
                    config=source.config,
                    credential=CredentialInput(
                        username=credentials.username, password=credentials.password
                    ),
                ),
                actor,
            )
        connection_id = saved["id"]
        authorizer = DorisAuthorizer(database, settings)
        grant = DorisGrantCommand(
            database=source.config.database,
            tables={"orders": ["event_id", "amount"]},
            source_isolation="tenant_database",
        )
        await authorizer.grant(connection_id, grant, actor)
        runs = RunService(database, settings)
        async with database.sessions.begin() as session:
            accepted = await runs.accept_generic(
                session,
                GenericRunCommand(
                    business_id="validation-business",
                    kind="SIMULATION",
                    mode="ANALYSIS",
                    request_id=new_id(),
                    scenario="doris-tool-test",
                    payload={},
                    snapshot=current_policy_fixture(),
                ),
                actor,
            )
        claim = await runs.claim(accepted.uid, kind="SIMULATION")
        assert claim is not None
        binding = DorisBinding(
            connection_id=connection_id,
            revision=1,
            database=source.config.database,
            tables=["orders"],
            max_rows=2,
        )
        context = DorisToolContext(
            execution=replace(claim.context, workload="agent.analysis"),
            tool_call_id="list",
            bindings=(binding,),
        )
        snapshots = DbSnapshotStore(database, claim)
        service = DataQueryService(
            authorizer,
            DorisConnector(runtime.pools),
            snapshots,
            settings.secret_key.get_secret_value(),
        )
        listed = await service.list_tables(
            ListDorisTablesQuery(connection_id=connection_id, database=source.config.database),
            context,
        )
        assert [item["table_name"] for item in listed["items"]] == ["orders"]
        described = await service.describe_table(
            DescribeDorisTableQuery(
                connection_id=connection_id, database=source.config.database, table="orders"
            ),
            replace(context, tool_call_id="describe"),
        )
        assert {column["column_name"] for column in described["columns"]} == {"event_id", "amount"}
        query_context = replace(context, tool_call_id="query")
        command = DorisQueryCommand(
            connection_id=connection_id,
            database=source.config.database,
            sql="SELECT event_id,amount FROM orders WHERE amount > :minimum ORDER BY event_id",
            parameters={"minimum": 0},
        )
        result = await service.query(command, query_context)
        assert result["returned_rows"] == 2 and result["truncated"]
        assert result == await service.query(command, query_context)
        async with database.sessions() as session:
            evidence = (
                await session.scalars(
                    select(RunSnapshot).where(RunSnapshot.run_id == claim.internal_id)
                )
            ).all()
            assert len(evidence) == 3 and all(row.attempt == claim.attempt for row in evidence)
        with pytest.raises(DomainError) as forbidden:
            await service.query(
                command.model_copy(update={"sql": "SELECT note FROM orders", "parameters": {}}),
                replace(context, tool_call_id="forbidden-column"),
            )
        assert forbidden.value.code == "DORIS_ACCESS_DENIED"
        await authorizer.grant(connection_id, grant.model_copy(update={"enabled": False}), actor)
        with pytest.raises(DomainError) as revoked:
            await service.query(command, query_context)
        assert revoked.value.code == "DORIS_ACCESS_DENIED"
        await runs.complete(
            claim,
            CompleteRunCommand(
                result={"verified": True}, trace=[], bundle_digest=claim.bundle_digest
            ),
        )
    finally:
        await runtime.close()
        await database.close()
