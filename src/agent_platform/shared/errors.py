"""执行失败的共享分类，供 DAG 根因归并和 Worker 重试保持同一语义。"""

from typing import Final


class ExecutionFailurePolicy:
    """只允许明确临时错误重试，未知错误按永久失败处理。"""

    RETRYABLE_CODES: Final[frozenset[str]] = frozenset(
        {"SOURCE_UNAVAILABLE", "QUERY_TIMEOUT", "POOL_TIMEOUT", "POOL_BUDGET_EXCEEDED"}
    )
    UPSTREAM_UNAVAILABLE: Final[str] = "UPSTREAM_UNAVAILABLE"
