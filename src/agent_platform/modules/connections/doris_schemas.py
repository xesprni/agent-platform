"""Agent Doris 的边界契约；身份、授权及凭据均不属于模型参数。"""

from dataclasses import dataclass
from typing import Final, Literal

from pydantic import Field

from agent_platform.modules.connections.tool_bindings import (
    DatabaseExecutionBinding as DatabaseExecutionBinding,
)
from agent_platform.modules.connections.tool_bindings import (
    DorisBinding as DorisBinding,
)
from agent_platform.modules.connections.tool_bindings import (
    DorisLimits as DorisLimits,
)
from agent_platform.modules.policies.schemas import ConnectionSnapshot, JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError, ExecutionContext


class DorisBindingMismatch(DomainError):
    """实时身份复验通过后、源端调用前的固定绑定不匹配。

    保留旧公开错误码；运行时仅凭此专用类型允许解释后继续。普通授权拒绝、
    Grant撤销及查询后范围变化仍是致命错误，不能仅按错误码推断可恢复。
    """

    CODE: Final = "DORIS_ACCESS_DENIED"

    def __init__(self) -> None:
        super().__init__(self.CODE, "所选连接和数据库未匹配本轮旧Doris工具绑定，本次未执行查询", 403)


class DorisToolNames:
    """平台目录名称；SDK 适配时仅转换不兼容的名称字符。"""

    LIST_TABLES = "doris.list_tables"
    DESCRIBE_TABLE = "doris.describe_table"
    QUERY = "doris.query"


class DatabaseToolNames:
    """通用账号执行的稳定目录名称，SDK wire 名由注册表统一生成。"""

    EXECUTE: Final = "database.execute"


class ListDorisTablesQuery(StrictModel):
    """游标由服务端签名，绑定连接版本和当前授权范围。"""

    connection_id: str
    catalog: Literal["internal"] = "internal"
    database: str
    cursor: str | None = None
    page_size: int = Field(default=25, ge=1, le=DorisLimits.PAGE_SIZE)


class DescribeDorisTableQuery(StrictModel):
    """查看一张已授权的表，不接受任意元数据语句。"""

    connection_id: str
    catalog: Literal["internal"] = "internal"
    database: str
    table: str


class DorisQueryCommand(StrictModel):
    """SELECT 值使用 :name 占位符，参数必须精确匹配。"""

    connection_id: str
    catalog: Literal["internal"] = "internal"
    database: str
    sql: str = Field(min_length=1, max_length=DorisLimits.MAX_SQL_LENGTH)
    parameters: JsonObject = Field(default_factory=dict)
    max_rows: int = Field(default=DorisLimits.MAX_ROWS, ge=1, le=DorisLimits.MAX_ROWS)
    timeout_ms: int = Field(default=DorisLimits.TIMEOUT_MS, ge=1, le=DorisLimits.TIMEOUT_MS)


class DorisGrantCommand(StrictModel):
    """管理员确认源端租户隔离后授予能力；普通 Profile 编辑不能扩大本授权。"""

    database: str = Field(min_length=1, max_length=64)
    tables: dict[str, list[str]] = Field(min_length=1, max_length=100)
    source_isolation: Literal["tenant_database", "tenant_views"]
    enabled: bool = True


@dataclass(frozen=True, kw_only=True)
class DorisToolContext:
    """仅由执行层构造，tool_call_id 来自 SDK 注入，不能由模型覆盖。"""

    execution: ExecutionContext
    tool_call_id: str
    bindings: tuple[DorisBinding, ...]


@dataclass(frozen=True, kw_only=True)
class DorisAccess:
    """经过实时撤权检查后的一次查询授权快照。"""

    connection: ConnectionSnapshot
    binding: DorisBinding
    columns: dict[str, list[str]]


@dataclass(frozen=True, kw_only=True)
class DatabaseToolContext:
    """账号执行的可信调用身份；模型不能提供运行、租户或调用标识。"""

    execution: ExecutionContext
    tool_call_id: str
    bindings: tuple[DatabaseExecutionBinding, ...]


@dataclass(frozen=True, kw_only=True)
class DatabaseAccountAccess:
    """实时身份与固定连接校验后的授权事实；SQL 权限仍由数据库账号裁定。"""

    connection: ConnectionSnapshot
    binding: DatabaseExecutionBinding
