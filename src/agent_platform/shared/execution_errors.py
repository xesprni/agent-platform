"""可信执行阶段分类；输入或证据拒绝不能因相同错误码被当成可兜底计算失败。"""

from enum import StrEnum
from typing import Final

from agent_platform.shared.contracts import DomainError


class FailureOrigin(StrEnum):
    """仅由服务端阶段赋值，不从用户、模型或持久错误 JSON 反序列化授权。"""

    UNKNOWN = "UNKNOWN"
    INPUT = "INPUT"
    AUTHORIZATION = "AUTHORIZATION"
    INTEGRITY = "INTEGRITY"
    EXECUTION = "EXECUTION"
    TIMEOUT = "TIMEOUT"


class ClassifiedExecutionError(DomainError):
    """携带可信来源的安全领域错误，保持原公开码和 HTTP 语义。"""

    def __init__(self, error: DomainError, origin: FailureOrigin) -> None:
        super().__init__(error.code, error.message, error.status_code)
        self.origin = origin


class ExecutionErrorBoundary:
    """节点内仍可能遇到实时撤权及固定资源拒绝，不能被计算阶段覆盖。"""

    AUTHORIZATION_CODES: Final = frozenset(
        {
            "LLM_ASSET_NOT_FOUND",
            "ASSET_DELETED",
            "CONNECTION_NOT_FOUND",
            "CONNECTION_DISABLED",
            "CONNECTION_DELETED",
            "CREDENTIAL_REVISION_UNVERIFIED",
            "LIST_NOT_FOUND",
            "LIST_DISABLED",
            "LIST_DELETED",
        }
    )
    INTEGRITY_CODES: Final = frozenset(
        {
            "ASSET_ENDPOINT_CHANGED",
            "LLM_EVIDENCE_MISMATCH",
            "LLM_CONTEXT_MISMATCH",
            "LLM_ASSET_SNAPSHOT_MISMATCH",
            "LLM_RESERVATION_CONFLICT",
            "LLM_OUTCOME_UNKNOWN",
            "DATABASE_OUTCOME_UNKNOWN",
            "WORKFLOW_EVIDENCE_MISMATCH",
            "WORKFLOW_CONTEXT_MISMATCH",
            "WORKFLOW_CONFIG_MISSING",
            "WORKFLOW_CHILD_MISSING",
            "WORKFLOW_PARENT_MISSING",
            "WORKFLOW_PARENT_INVALID",
            "WORKFLOW_CALL_CYCLE",
            "WORKFLOW_DEPTH_EXCEEDED",
            "WORKFLOW_AGENT_FAILED",
            "WORKFLOW_POLICY_FAILED",
            "WORKFLOW_AGENT_NOT_PUBLISHED",
            "WORKFLOW_AGENT_REVISION_INVALID",
            "WORKFLOW_UNAVAILABLE",
            "SNAPSHOT_WRITE_FAILED",
            "LLM_EVIDENCE_LIMIT",
            "CONNECTION_REVISION_NOT_FOUND",
            "CONNECTION_REVISION_CONFLICT",
            "CONNECTION_SNAPSHOT_MISMATCH",
            "LIST_REVISION_NOT_FOUND",
            "LIST_CONTRACT_MISMATCH",
            "FEATURE_DECLARATION_MISSING",
            "INVALID_FIXED_COMPONENT",
            "FEATURE_EVIDENCE_MISMATCH",
            "LIST_EVIDENCE_MISMATCH",
            "SNAPSHOT_MISSING",
            "SNAPSHOT_NOT_PERSISTED",
            "SNAPSHOT_IMMUTABLE",
            "REPLAY_FETCH_FORBIDDEN",
            "STALE_ATTEMPT",
            "BUNDLE_DIGEST_MISMATCH",
        }
    )

    @classmethod
    def in_node(cls, error: DomainError) -> FailureOrigin:
        """仅从已进入计算的节点调用；受保护的拒绝优先，普通计算错误才可兜底。"""
        known = failure_origin(error)
        if known != FailureOrigin.UNKNOWN:
            return known
        if error.code in cls.AUTHORIZATION_CODES:
            return FailureOrigin.AUTHORIZATION
        if error.code in cls.INTEGRITY_CODES:
            return FailureOrigin.INTEGRITY
        if error.code == "DEADLINE_EXCEEDED":
            return FailureOrigin.TIMEOUT
        return FailureOrigin.EXECUTION


def failure_origin(error: DomainError) -> FailureOrigin:
    """未标注错误保守不兜底；HTTP 权限拒绝始终优先，不允许外层误标。"""
    if error.status_code in {401, 403}:
        return FailureOrigin.AUTHORIZATION
    if isinstance(error, ClassifiedExecutionError):
        return error.origin
    return FailureOrigin.UNKNOWN
