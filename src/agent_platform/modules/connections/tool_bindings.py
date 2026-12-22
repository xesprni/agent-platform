"""数据库工具的固定绑定与预算；供 Agent 和策略节点共用，无运行身份。"""

from typing import Literal

from pydantic import Field

from agent_platform.modules.connections.execution_schemas import ExecutionLimits
from agent_platform.shared.schemas import StrictModel


class DorisLimits:
    """服务端硬上限，Profile 只能进一步收紧。"""

    MAX_ROWS = 1000
    MAX_BYTES = 1048576
    TIMEOUT_MS = 30000
    PAGE_SIZE = 100
    MAX_SQL_LENGTH = 32000


class DorisBinding(StrictModel):
    """Profile 的固定引用；真实授权还必须与管理员配置的 Grant 取交集。"""

    connection_id: str
    revision: int = Field(ge=1)
    catalog: Literal["internal"] = "internal"
    database: str = Field(min_length=1, max_length=64)
    tables: list[str] = Field(min_length=1, max_length=100)
    max_rows: int = Field(default=DorisLimits.MAX_ROWS, ge=1, le=DorisLimits.MAX_ROWS)
    timeout_ms: int = Field(default=DorisLimits.TIMEOUT_MS, ge=1, le=DorisLimits.TIMEOUT_MS)


class DatabaseExecutionBinding(StrictModel):
    """显式选择数据库账号权限；局部协议不改变旧 Doris 绑定和历史 Profile。

    固定连接修订只决定端点与默认命名空间，不维护库表列许可。预算仅限制
    返回结果和执行时间，max_rows 不限制 DML 实际影响行数。
    """

    binding_protocol_version: Literal[1]
    access_mode: Literal["database_account"]
    connection_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)
    max_rows: int = Field(
        default=ExecutionLimits.DEFAULT_MAX_ROWS,
        strict=True,
        ge=1,
        le=ExecutionLimits.MAX_SAFE_INTEGER,
        description="账号工具允许返回的行数；调用未指定时仍默认1000行，实际结果受返回字节预算约束",
    )
    timeout_ms: int = Field(default=ExecutionLimits.TIMEOUT_MS, ge=1, le=ExecutionLimits.TIMEOUT_MS)


