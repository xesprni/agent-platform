"""数据连接器窄接口与统一结果，避免 ORM/驱动对象泄漏到规则层。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Protocol

from pydantic import JsonValue, RootModel

from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation, JsonObject
from agent_platform.shared.contracts import DomainError, ExecutionContext


@dataclass(frozen=True, kw_only=True)
class FetchRequest:
    """固定连接/操作和已经绑定的参数，不接受任意客户端或连接字符串。"""

    connection: ConnectionSnapshot
    operation: DataOperation
    parameters: JsonObject


@dataclass(frozen=True, kw_only=True)
class QueryRequest:
    """供规则和已授权 Doris 工具共用的受限查询参数。"""

    sql: str
    parameters: JsonObject = field(default_factory=dict)
    max_rows: int = 1000
    max_bytes: int = 1048576
    timeout_seconds: float = 10

    def __post_init__(self) -> None:
        if (
            not 1 <= self.max_rows <= 10000
            or not 1 <= self.max_bytes <= 10485760
            or not 0 < self.timeout_seconds <= 300
        ):
            raise DomainError("INVALID_QUERY_BUDGET", "查询预算超出允许范围")


@dataclass(frozen=True, kw_only=True)
class ColumnMetadata:
    """驱动未通过公共接口提供精确列类型时明确标为 unknown。"""

    name: str
    type: str = "unknown"


@dataclass(frozen=True, kw_only=True)
class ConnectorResult:
    """保留截断事实；是否能进入规则由 DataOperation 质量策略决定。"""

    value: JsonObject
    truncated: bool = False
    columns: tuple[ColumnMetadata, ...] = ()


class DataConnector(Protocol):
    """新增连接类型只实现本接口并注册，不修改 Runner 分支。"""

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        """执行只读操作，失败抛出已脱敏的 DomainError。"""
        ...


class ConnectorRegistry:
    """显式能力注册；配置中未知类型直接失败，不回退其他连接器。"""

    def __init__(self, connectors: dict[str, DataConnector] | None = None) -> None:
        self._connectors = dict(connectors or {})

    def register(self, kind: str, connector: DataConnector) -> None:
        """装配阶段注册唯一类型，避免运行中悄悄替换实现。"""
        if kind in self._connectors:
            raise ValueError(f"连接器已注册：{kind}")
        self._connectors[kind] = connector

    def get(self, kind: str) -> DataConnector:
        """未知能力返回业务错误，发布预检可据此判断目标环境可加载性。"""
        if kind not in self._connectors:
            raise DomainError("CONNECTOR_UNAVAILABLE", f"运行环境未注册 {kind} 连接器", 503)
        return self._connectors[kind]


def remaining_seconds(context: ExecutionContext) -> float | None:
    """总deadline包含池等待；None表示无总时限，有限时间必须带时区。"""
    if context.deadline is None:
        return None
    if context.deadline.tzinfo is None:
        raise DomainError("INVALID_DEADLINE", "执行截止时间必须带时区")
    remaining = (context.deadline - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        raise DomainError("DEADLINE_EXCEEDED", "运行已超过截止时间", 408)
    return remaining


def bounded_timeout(context: ExecutionContext, operation_seconds: float) -> float:
    """外部操作保留自身时限，仅在父运行有更短期限时进一步收紧。"""
    remaining = remaining_seconds(context)
    return min(operation_seconds, remaining) if remaining is not None else operation_seconds


def json_scalar(value: object) -> JsonValue:
    """Decimal 保留精度为字符串，日期为 ISO；二进制/未知类型明确拒绝。"""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    try:
        return RootModel[JsonValue].model_validate(value).root
    except ValueError as error:
        raise DomainError("UNSUPPORTED_DATA_TYPE", "数据源返回不支持的类型") from error
