"""外部账号单语句执行协议；权限由源端账号决定，返回预算不限制修改行数。"""

from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import Field

from agent_platform.shared.schemas import JsonObject, StrictModel


class ExecutionLimits:
    """执行默认值与资源上限；行数只受配置及JSON精确整数表示边界约束。"""

    DEFAULT_MAX_ROWS: Final = 1000
    MAX_SAFE_INTEGER: Final = 9007199254740991
    MAX_BYTES: Final = 1048576
    MAX_SQL_LENGTH: Final = 32000
    TIMEOUT_MS: Final = 30000
    ADAPTER_MAX_BYTES: Final = 10485760
    ADAPTER_TIMEOUT_SECONDS: Final = 300
    RECEIPT_DEFAULT_PAGE: Final = 30
    RECEIPT_MAX_PAGE: Final = 100


class ExecutionResultKind(StrEnum):
    """由驱动是否返回列判断结果类型，空结果集仍为 rows。"""

    ROWS = "rows"
    COMMAND = "command"


class CompletionState(StrEnum):
    """completed 表示本次命令已确认；accepted 不保证异步作业完成。"""

    COMPLETED = "completed"
    ACCEPTED = "accepted"
    UNKNOWN = "unknown"


class RowcountSemantics(StrEnum):
    """MySQL 驱动启用 FOUND_ROWS，UPDATE 返回匹配行数；未知数值保持空。"""

    MATCHED = "matched"
    DRIVER_REPORTED = "driver_reported"
    UNKNOWN = "unknown"


class ExecutionReceiptStatus(StrEnum):
    """预留是未确认事实；未知允许原发送者补充确定观察。"""

    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


class SqlExecutionCommand(StrictModel):
    """执行一条原文 SQL；:name 为值占位符，可信身份和连接配置不属于输入。"""

    connection_id: str = Field(min_length=1, max_length=128)
    sql: str = Field(min_length=1, max_length=ExecutionLimits.MAX_SQL_LENGTH)
    parameters: JsonObject = Field(default_factory=dict)
    max_rows: int = Field(
        default=ExecutionLimits.DEFAULT_MAX_ROWS,
        strict=True,
        ge=1,
        le=ExecutionLimits.MAX_SAFE_INTEGER,
        description="默认返回至多1000行；需要更多行时显式设置，实际仍受固定绑定、返回字节和超时预算约束",
    )
    timeout_ms: int = Field(default=ExecutionLimits.TIMEOUT_MS, ge=1, le=ExecutionLimits.TIMEOUT_MS)


class ExecutionColumn(StrictModel):
    """公共驱动无法保证精确类型时标记 unknown。"""

    name: str
    type: str = "unknown"


class SqlExecutionResult(StrictModel):
    """持久执行事实；unknown 禁止自动重发，先凭 execution_id 核验源端状态。"""

    execution_id: str
    result_kind: ExecutionResultKind
    columns: list[ExecutionColumn] = Field(default_factory=list)
    rows: list[JsonObject] = Field(default_factory=list)
    returned_rows: int = 0
    truncated: bool = False
    affected_rows: int | None = None
    rowcount_semantics: RowcountSemantics = RowcountSemantics.UNKNOWN
    completion_state: CompletionState
    source_query_id: str | None = None
    source_job_id: str | None = None
    connection_revision: int
    credential_generation: str | None = None
    elapsed_ms: int = 0
    captured_at: datetime
    evidence_ref: str
    error_code: str | None = None
    source_error_code: int | None = None


class GetDatabaseExecutionReceiptQuery(StrictModel):
    """只读取单次已持久执行身份，不触发任何源端请求。"""

    execution_id: str = Field(min_length=1, max_length=36)


class DatabaseExecutionReceiptSummary(StrictModel):
    """私人回执摘要；列表不选择或反序列化完整结果 JSON。"""

    execution_id: str
    run_id: str
    connection_id: str
    connection_revision: int
    status: ExecutionReceiptStatus
    completion_state: CompletionState
    error_code: str | None
    source_error_code: int | None
    created_at: datetime
    observed_at: datetime | None


class DatabaseExecutionReceiptView(DatabaseExecutionReceiptSummary):
    """私人回执详情；不含令牌、指纹、SQL/参数或秘密正文。"""

    result: SqlExecutionResult | None


class ListDatabaseExecutionReceiptsQuery(StrictModel):
    """按私人运行有界分页，只读取摘要，详情通过 execution_id 单独加载。"""

    run_id: str = Field(min_length=1, max_length=36)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(
        default=ExecutionLimits.RECEIPT_DEFAULT_PAGE, ge=1, le=ExecutionLimits.RECEIPT_MAX_PAGE
    )


class DatabaseExecutionReceiptPage(StrictModel):
    """回执列表及私人运行内总数。"""

    items: list[DatabaseExecutionReceiptSummary]
    total: int
