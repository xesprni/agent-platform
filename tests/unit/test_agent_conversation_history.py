"""失败历史仅投影普通文本；未知结果不被伪装为成功或可重放操作。"""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent_platform.modules.agents.conversation_history import (
    ConversationHistoryLimits,
    ConversationHistoryProjection,
    HistoricalMessage,
)
from agent_platform.modules.connections.execution_schemas import ExecutionReceiptStatus


def test_history_budget_prefers_recent_text_without_tool_calls_or_broken_utf8():
    history = [HistoricalMessage(identifier=f"source-{index}", role="user" if index % 2 else "assistant",
        content="中文上下文" * 300) for index in range(100)]
    messages = ConversationHistoryProjection._messages(history, context_budget=16000)
    assert messages[-1].id == "source-99"
    assert len(messages) < len(history)
    assert sum(len(str(message.content).encode("utf-8")) for message in messages) <= 4000
    assert all(isinstance(message, (HumanMessage, AIMessage)) and not isinstance(message, ToolMessage)
               for message in messages)
    assert not any(message.tool_calls for message in messages if isinstance(message, AIMessage))
    assert all("�" not in str(message.content) for message in messages)
    assert messages[0].content == ConversationHistoryLimits.NOTICE


def test_unknown_receipt_never_injects_partial_result_or_claims_rollback():
    for status in [ExecutionReceiptStatus.PENDING, ExecutionReceiptStatus.OUTCOME_UNKNOWN]:
        content = ConversationHistoryProjection.receipt_text("call-1", status, '{"secret_partial":"不可采用"}')
        assert "结果未知" in content and "禁止自动重发" in content
        assert "secret_partial" not in content and "不可采用" not in content


def test_returned_receipt_preserves_bounded_result_and_accepted_semantics():
    for status in [None, ExecutionReceiptStatus.COMPLETED]:
        result = '{"completion":"accepted","columns":["score"],"rows":[[1]]}'
        content = ConversationHistoryProjection.receipt_text("call-2", status, result)
        assert result in content and "accepted仍只代表受理" in content
        assert "不授权新调用" in content
    content = ConversationHistoryProjection.receipt_text("call-3", None, "汉" * 10000)
    assert content.count("汉") * len("汉".encode()) <= ConversationHistoryLimits.RESULT_BYTES
    assert "�" not in content


def test_unrecognized_and_rejected_receipts_do_not_use_result_body():
    for status in [ExecutionReceiptStatus.REJECTED, "FUTURE_STATE"]:
        content = ConversationHistoryProjection.receipt_text("call-4", status, '{"unsafe":"未确认"}')
        assert "unsafe" not in content
