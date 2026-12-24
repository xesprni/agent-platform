"""工具明确失败的模型反馈策略；未知副作用和运行控制错误继续终止。"""
from typing import Final

from langchain_core.messages import ToolMessage

from agent_platform.modules.agents.tools.revision_errors import CandidateRevisionArgumentMismatch
from agent_platform.modules.connections.doris_schemas import DorisBindingMismatch
from agent_platform.modules.knowledge.resources import KnowledgeTool
from agent_platform.shared.contracts import DomainError, ToolFeedbackError
from agent_platform.shared.json import canonical_json


class RecoverableToolErrors:
    """显式输入拒绝优先；旧错误码仅兼容已核实来源，未知异常仍终止。"""

    CODES: Final = frozenset({
        "DATABASE_INVALID_ARGUMENT", "SQL_PARAMETER_MISMATCH", "DATABASE_TRANSACTION_UNSUPPORTED",
        "DATABASE_SOURCE_REJECTED", "DATABASE_SOURCE_PERMISSION_DENIED", "UNSUPPORTED_DATA_TYPE",
        "DATA_OPERATION_NOT_FOUND", "TABLE_NOT_FOUND", "COLUMN_NOT_FOUND",
        "INVALID_TOOL_ARGUMENTS", "DATABASE_EXECUTION_NOT_FOUND",
    })

    @classmethod
    def message(cls, error: Exception, *, name: str, tool_call_id: str) -> ToolMessage | None:
        """保持原调用ID；模型可以修正参数后建立新的明确调用，平台不自动执行工具。"""
        next_action = "检查参数和源端能力，必要时修正后重新调用；不要假定已执行或回滚"
        if (name in KnowledgeTool and isinstance(error, DomainError)
                and error.code in KnowledgeTool.recoverable_codes() and error.status_code < 500):
            code, message = error.code, "知识资源路径或查询不可用"
            next_action = "请在当前授权库中重新浏览目录，使用返回的路径或修正查询参数。"
        elif isinstance(error, CandidateRevisionArgumentMismatch):
            code, message = error.code, error.message
            next_action = (
                "先读取当前绑定候选及已成功工具结果，保留已有修改；根据读取返回的revision重新评估剩余修改，"
                "使用新的tool_call_id和明确修订发起新调用。不要重做已成功操作或直接原样重试；平台不会自动重放。"
            )
        elif isinstance(error, DorisBindingMismatch):
            code, message = error.code, error.message
            next_action = (
                "检查本轮已授权工具与固定绑定；database_execute仅在本轮已启用且绑定时可用。"
                "不要原样重试或扩大授权；无可用工具时向用户说明限制。"
            )
        elif isinstance(error, ToolFeedbackError):
            code, message, next_action = error.code, error.message, error.correction
        elif isinstance(error, DomainError) and error.code in cls.CODES:
            code, message = error.code, error.message
        else:
            return None
        return ToolMessage(name=name, tool_call_id=tool_call_id, status="error", content=canonical_json({
            "error": {"code": code, "message": message, "recoverable": True,
                      "next_action": next_action}}))
