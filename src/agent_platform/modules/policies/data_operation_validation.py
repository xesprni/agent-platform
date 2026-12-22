"""数据操作定义的纯静态预检，供完整编译与候选工具共用；不访问数据源。"""

from agent_platform.modules.policies.compiler import validate_schema
from agent_platform.modules.policies.schemas import ConnectionSnapshot, DataOperation
from agent_platform.shared.contracts import InputRejectedError


def validate_data_operation(operation: DataOperation, connection: ConnectionSnapshot) -> None:
    """校验schema与来源类型/查询路径；外部权限、证据及真实数据另行检查。"""
    validate_schema(operation.input_schema)
    validate_schema(operation.output_schema)
    if connection.kind in {"sql", "doris", "postgresql", "sqlserver", "clickhouse", "starrocks"}:
        from agent_platform.adapters.connectors.sql import validate_read_query

        validate_read_query(
            operation.query or "",
            dialect={
                "postgresql": "postgres",
                "sqlserver": "tsql",
                "clickhouse": "clickhouse",
            }.get(connection.kind, "mysql"),
        )
    elif connection.kind != "http":
        raise InputRejectedError("INVALID_DATA_CONNECTION", "结果专用连接不能作为取数操作")
    elif (
        not operation.path or not operation.path.startswith("/") or operation.path.startswith("//")
    ):
        raise InputRejectedError("INVALID_HTTP_PATH", "HTTP 操作必须使用固定相对路径")
