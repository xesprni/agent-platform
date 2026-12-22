"""失败证据按存储预算降级，不让过大诊断阻止权威失败/超时收尾。"""

from typing import Final

from pydantic import JsonValue

from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.orchestration.policy_runner import EvaluationError
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


class FailureEvidence:
    """保留完整 trace 优先；超预算时保留有界节点状态，显式标记省略。"""

    MAX_NODES: Final[int] = 256
    MAX_TEXT: Final[int] = 256
    MAX_ERROR_TEXT: Final[int] = 128
    SUMMARY_FIELDS: Final[tuple[str, ...]] = (
        "node_id",
        "status",
        "error_code",
        "evidence_key",
        "elapsed_ms",
    )

    @classmethod
    def build(cls, error: DomainError, maximum_bytes: int) -> JsonObject:
        """输入为可信领域错误；输出包括安全消息、trace 与截断计数，限制 UTF-8 字节数。"""
        trace = error.trace if isinstance(error, EvaluationError) else []
        result: JsonObject = {
            "error": {
                "code": error.code[: cls.MAX_ERROR_TEXT],
                "message": error.message[: cls.MAX_ERROR_TEXT],
            },
            "trace": [],
            "trace_truncated": False,
            "omitted_nodes": 0,
        }
        full_trace: list[JsonValue] = [node for node in trace]
        full: JsonObject = {**result, "trace": full_trace}
        if len(trace) <= cls.MAX_NODES and len(canonical_json(full).encode()) <= maximum_bytes:
            return full
        result["trace_truncated"] = True
        selected: list[JsonValue] = []
        result["trace"] = selected
        result["omitted_nodes"] = len(trace)
        for node in trace[: cls.MAX_NODES]:
            summary: JsonObject = {}
            for key in cls.SUMMARY_FIELDS:
                value = node.get(key)
                if isinstance(value, str):
                    summary[key] = value[: cls.MAX_TEXT]
                elif value is None or isinstance(value, (int, float, bool)):
                    summary[key] = value
            selected.append(summary)
            result["omitted_nodes"] = len(trace) - len(selected)
            if len(canonical_json(result).encode()) > maximum_bytes:
                selected.pop()
                result["omitted_nodes"] = len(trace) - len(selected)
                break
        return result
