"""Doris 用例契约测试；连接器替身仅验证编排，不作为真实 Doris 连通证据。"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.adapters.connectors.base import ColumnMetadata, ConnectorResult, QueryRequest
from agent_platform.adapters.connectors.sql import TableDescriptionRequest
from agent_platform.modules.connections.data_query import DataQueryService
from agent_platform.modules.connections.doris_schemas import (
    DescribeDorisTableQuery,
    DorisAccess,
    DorisBinding,
    DorisQueryCommand,
    DorisToolContext,
    ListDorisTablesQuery,
)
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import DomainError, ExecutionContext


class AuthorizationProbe:
    """可以在外部调用结束时收窄授权，复现真实撤权竞态。"""

    def __init__(self, access: DorisAccess) -> None:
        self.access = access

    async def authorize(self, connection_id: str, database_name: str,
                        context: DorisToolContext) -> DorisAccess:
        return self.access


class EvidenceProbe:
    """记录保存次数，用于确认恢复不重查且错误不写成功证据。"""

    def __init__(self) -> None:
        self.items: dict[str, JsonObject] = {}

    async def get(self, key: str) -> JsonObject | None:
        return self.items.get(key)

    async def put(self, key: str, value: JsonObject) -> None:
        self.items[key] = value


class ConnectorProbe:
    """返回可控制的外部结果；撤权发生在查询前后两次授权之间。"""

    def __init__(self, authorization: AuthorizationProbe) -> None:
        self.authorization = authorization
        self.result = ConnectorResult(value={"rows": [], "columns": ["amount"]},
                                      columns=(ColumnMetadata(name="amount", type="decimal"),))
        self.calls: list[QueryRequest] = []
        self.revoke = False
        self.error: DomainError | None = None

    async def query(self, connection: ConnectionSnapshot, request: QueryRequest,
                    context: ExecutionContext) -> ConnectorResult:
        self.calls.append(request)
        if self.error:
            raise self.error
        if self.revoke:
            self.authorization.access = replace(self.authorization.access, columns={"orders": ["user_id"]})
        return self.result

    async def describe_table(self, connection: ConnectionSnapshot, request: TableDescriptionRequest,
                             context: ExecutionContext) -> ConnectorResult:
        return await self.query(connection, QueryRequest(sql="metadata"), context)


@pytest.fixture
def harness():
    """只使用合成身份和连接配置，无数据库及网络访问。"""
    binding = DorisBinding(connection_id="warehouse", revision=1, database="review", tables=["orders"], max_rows=5, timeout_ms=1000)
    connection = ConnectionSnapshot.model_validate({"id": "warehouse", "revision": 1, "kind": "doris",
        "config": {"host": "warehouse.test", "database": "review"}})
    context = DorisToolContext(tool_call_id="call-1", bindings=(binding,), execution=ExecutionContext(
        tenant_id="test", actor_id="test", run_id="test", attempt_token="test", workload="agent.analysis",
        deadline=datetime.now(UTC) + timedelta(seconds=30), as_of_time=datetime.now(UTC)))
    authorization = AuthorizationProbe(DorisAccess(connection=connection, binding=binding,
                                                   columns={"orders": ["user_id", "amount"]}))
    connector, evidence = ConnectorProbe(authorization), EvidenceProbe()
    return DataQueryService(authorization, connector, evidence, "unit-test-key"), connector, evidence, context


async def test_empty_result_is_successful_and_resume_reuses_evidence(harness) -> None:
    service, connector, evidence, context = harness
    command = DorisQueryCommand(connection_id="warehouse", database="review", sql="SELECT amount FROM orders")
    result = await service.query(command, context)
    assert result["status"] == "SUCCEEDED" and result["rows"] == []
    assert result["columns"] == [{"name": "amount", "type": "decimal"}]
    assert result["truncated"] is False and result["returned_rows"] == 0
    assert await service.query(command, context) == result
    assert len(connector.calls) == len(evidence.items) == 1
    assert connector.calls[0].max_rows == 5 and connector.calls[0].timeout_seconds == 1
    with pytest.raises(DomainError, match="同一工具调用") as error:
        await service.query(command.model_copy(update={"sql": "SELECT user_id FROM orders"}), context)
    assert error.value.code == "TOOL_CALL_CONFLICT"


@pytest.mark.parametrize("operation", ["query", "list", "describe"])
async def test_midflight_column_revocation_prevents_return_and_snapshot(harness, operation) -> None:
    service, connector, evidence, context = harness
    connector.revoke = True
    with pytest.raises(DomainError) as error:
        if operation == "query":
            await service.query(DorisQueryCommand(connection_id="warehouse", database="review", sql="SELECT amount FROM orders"), context)
        elif operation == "list":
            await service.list_tables(ListDorisTablesQuery(connection_id="warehouse", database="review"), context)
        else:
            await service.describe_table(DescribeDorisTableQuery(connection_id="warehouse", database="review", table="orders"), context)
    assert error.value.code == "DORIS_ACCESS_DENIED"
    assert evidence.items == {}


async def test_truncation_is_preserved_and_failure_is_not_empty_success(harness) -> None:
    service, connector, evidence, context = harness
    connector.result = ConnectorResult(value={"rows": [{"amount": "1.10"}], "columns": ["amount"]}, truncated=True)
    command = DorisQueryCommand(connection_id="warehouse", database="review", sql="SELECT amount FROM orders")
    result = await service.query(command, context)
    assert result["truncated"] is True and result["returned_rows"] == 1
    connector.error = DomainError("QUERY_TIMEOUT", "internal diagnostics")
    with pytest.raises(DomainError) as error:
        await service.query(command, replace(context, tool_call_id="new-observation"))
    assert error.value.code == "DORIS_QUERY_TIMEOUT" and "internal diagnostics" not in error.value.message
    assert len(evidence.items) == 1


@pytest.mark.parametrize("source_code,recoverable", [(1064, True), (2013, False), (9999, False)])
async def test_real_connector_failure_policy_preserves_only_explicit_source_rejection(harness, source_code, recoverable):
    """实际SQLConnector分类真实驱动异常类型；连接租约为故障注入替身。"""
    from contextlib import asynccontextmanager

    from sqlalchemy.exc import OperationalError

    from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
    from agent_platform.adapters.connectors.sql import SQLConnector
    from agent_platform.shared.contracts import ToolFeedbackError

    service, _, evidence, context = harness
    class FailingPools:
        @asynccontextmanager
        async def lease(self, connection, execution):
            raise OperationalError("private-statement", {}, Exception(source_code, "private-driver-detail"))
            yield
    service.connector = SQLConnector(FailingPools())
    with pytest.raises(DomainError) as caught:
        await service.query(DorisQueryCommand(connection_id="warehouse", database="review", sql="SELECT amount FROM orders"), context)
    assert caught.value.code == "DORIS_QUERY_FAILED"
    assert isinstance(caught.value, ToolFeedbackError) is recoverable
    assert (RecoverableToolErrors.message(caught.value, name="doris_query", tool_call_id="exact") is not None) is recoverable
    assert "private" not in caught.value.message and evidence.items == {}


async def test_source_rejection_never_masks_post_query_grant_revocation(harness):
    from agent_platform.shared.contracts import ToolFeedbackError
    service, connector, _, context = harness
    async def rejected(connection, request, execution):
        connector.authorization.access = replace(connector.authorization.access, columns={"orders": ["user_id"]})
        raise ToolFeedbackError("SQL_SOURCE_REJECTED", "源端明确拒绝")
    connector.query = rejected
    with pytest.raises(DomainError) as caught:
        await service.query(DorisQueryCommand(connection_id="warehouse", database="review", sql="SELECT amount FROM orders"), context)
    assert type(caught.value) is DomainError and caught.value.code == "DORIS_ACCESS_DENIED"
