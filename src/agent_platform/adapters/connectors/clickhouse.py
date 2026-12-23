"""ClickHouse HTTP(S)只读取数，服务端类型参数与有界响应独立于HTTP API资源。"""

from __future__ import annotations

import asyncio
import json
import math
from functools import lru_cache

import httpx
from sqlglot import exp

from agent_platform.adapters.connectors.base import (
    ColumnMetadata,
    ConnectorResult,
    FetchRequest,
    QueryRequest,
    bounded_timeout,
)
from agent_platform.adapters.connectors.sql import validate_read_query
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.modules.policies.compiler import canonical_json
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject
from agent_platform.shared.contracts import DomainError, ExecutionContext, InputRejectedError
from agent_platform.shared.schemas import JSON_OBJECT_LIST_ADAPTER


@lru_cache(maxsize=512)
def _render_read(source: str) -> tuple[str, frozenset[str]]:
    """缓存只读 SQL 和占位符集合，隔离参数与本次读取预算。"""
    query = validate_read_query(source, dialect="clickhouse")
    return query.sql(dialect="clickhouse"), frozenset(item.name for item in query.find_all(exp.Placeholder))


async def read_clickhouse(
    client: httpx.AsyncClient, connection: ConnectionSnapshot, request: QueryRequest,
) -> ConnectorResult:
    """固定JSON输出和只读设置；值通过param_传输，绝不拼入SQL。"""
    rendered, names = _render_read(request.sql)
    if names != set(request.parameters):
        raise InputRejectedError("SQL_PARAMETER_MISMATCH", "SQL参数必须与绑定占位符一致")
    params = {
        "database": connection.config.database or "default", "readonly": "1",
        "max_execution_time": str(max(1, math.ceil(request.timeout_seconds))),
    }
    for name, value in request.parameters.items():
        if not isinstance(value, (str, int, float, bool)) or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise InputRejectedError("SQL_PARAMETER_MISMATCH", "ClickHouse当前仅支持有限数值、布尔或字符串参数")
        params[f"param_{name}"] = str(int(value)) if isinstance(value, bool) else str(value)
    sql = (
        f"SELECT * FROM ({rendered}) AS _bounded_query "
        f"LIMIT {request.max_rows + 1} FORMAT JSON"
    )
    # 外层仍约束总时间；超大单元格和源端错误追加正文均不作为成功结果。
    body = bytearray()
    async with client.stream(
        "POST", "/", params=params, content=sql.encode(),
        headers={"Accept-Encoding": "identity", "Content-Type": "text/plain; charset=utf-8"},
    ) as response:
        if response.status_code != 200:
            raise DomainError("SQL_SOURCE_REJECTED", "ClickHouse查询失败，请检查语法、账号权限和来源状态", 502)
        async for chunk in response.aiter_bytes(chunk_size=65536):
            body.extend(chunk)
            if len(body) > min(10485760, max(65536, request.max_bytes * 2)):
                raise DomainError("QUERY_RESPONSE_TOO_LARGE", "ClickHouse响应超出读取预算", 502)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("meta"), list):
            raise ValueError("missing metadata")
        meta = payload["meta"]
        if any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
               or not isinstance(item.get("type"), str) for item in meta):
            raise ValueError("invalid metadata")
        columns = [item["name"] for item in meta]
        if len(columns) != len(set(columns)):
            raise ValueError("duplicate columns")
        data = JSON_OBJECT_LIST_ADAPTER.validate_python(payload["data"])
        if "exception" in payload or any(set(row) != set(columns) for row in data):
            raise ValueError("invalid rows")
    except (ValueError, KeyError, TypeError) as error:
        raise DomainError("SQL_SOURCE_ERROR", "ClickHouse未返回完整的JSON查询结果", 502) from error
    rows: list[JsonObject] = []
    size = len(canonical_json({"rows": [], "columns": columns}).encode())
    truncated = len(data) > request.max_rows
    for row in data[:request.max_rows]:
        size += len(canonical_json(row).encode()) + 1
        if size > request.max_bytes:
            truncated = True
            break
        rows.append(row)
    return ConnectorResult(
        value={"columns": columns, "rows": list(rows)}, truncated=truncated,
        columns=tuple(ColumnMetadata(name=item["name"], type=item["type"]) for item in meta),
    )


class ClickHouseConnector:
    """沿用平台来源额度、版本租约及超时，数据库管理不暴露任意HTTP请求。"""

    def __init__(self, pools: PoolRegistry) -> None:
        self._pools = pools

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        """将Workflow固定取数操作转换为受控查询。"""
        operation = request.operation
        return await self.query(request.connection, QueryRequest(
            sql=operation.query or "", parameters=request.parameters,
            max_rows=operation.max_rows, max_bytes=operation.max_bytes,
            timeout_seconds=operation.timeout_seconds,
        ), context)

    async def query(
        self, connection: ConnectionSnapshot, request: QueryRequest, context: ExecutionContext,
    ) -> ConnectorResult:
        """响应与驱动异常均脱敏，取消由上下文回收HTTP流。"""
        try:
            async with asyncio.timeout(bounded_timeout(context, request.timeout_seconds)):
                async with self._pools.lease(connection, context) as resource:
                    if resource.client is None:
                        raise DomainError("CONNECTOR_KIND_MISMATCH", "ClickHouse需要HTTP数据库池")
                    return await read_clickhouse(resource.client, connection, request)
        except (TimeoutError, httpx.TimeoutException) as error:
            raise DomainError("QUERY_TIMEOUT", "数据查询超时", 504) from error
        except httpx.HTTPError as error:
            raise DomainError("SOURCE_UNAVAILABLE", "ClickHouse来源不可用", 503) from error
