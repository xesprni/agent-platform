"""数据连接器的公开装配入口。"""

from agent_platform.adapters.connectors.base import (
    ConnectorRegistry,
    ConnectorResult,
    FetchRequest,
    QueryRequest,
)
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.connectors.sql import DorisConnector, SQLConnector

__all__ = [
    "ConnectorRegistry",
    "ConnectorResult",
    "FetchRequest",
    "QueryRequest",
    "HTTPConnector",
    "DorisConnector",
    "SQLConnector",
]
