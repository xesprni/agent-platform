"""上下文工作副本的证据投影：大候选与结果保留定位，不冒充完整正文。

仅用于已返回模型的历史；不修改原始消息、工具回执或待执行调用。用户文本由
压缩器原样保留。本模块为大对象生成摘要、可读路径和状态，避免重复提交整份候选。
"""

import hashlib
import json
from typing import Final

from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, ToolMessage
from langchain_openai.chat_models.base import (
    _convert_from_v1_to_chat_completions,
    _convert_message_to_dict,
)
from pydantic import JsonValue

from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JSON_VALUE_LIST_ADAPTER


class EvidenceProjectionLimits:
    """只限制工作副本，原始材料仍保留在运行消息与工具事件中。"""

    CONTENT_LIST_ADAPTER: Final = JSON_VALUE_LIST_ADAPTER
    MAX_ITEMS: Final = 12
    MAX_DEPTH: Final = 4
    MAX_KEY_CHARACTERS: Final = 80
    RISK_MARKERS: Final = ("OUTCOME_UNKNOWN", "PENDING", "FAILED", "TIMED_OUT", "CANCELLED", "ACCEPTED", "结果未知", "未确认", "禁止自动重发")
    WARNING: Final = "此为证据索引，非完整原文；不能推断写入成功或回滚。结果未知或PENDING时核验原回执，禁止重发副作用操作。"


def visible_message(message: BaseMessage) -> JsonObject:
    """复用锁定Chat Completions适配器的实际可见字段，排除artifact/隐藏推理等内部元数据。

    工作消息本身不删除audio/function_call等协议字段；此投影只用于估算、指纹和摘要。
    额外消息ID用于证据定位，不用于执行请求或授权。
    """
    converted = _convert_from_v1_to_chat_completions(message) if isinstance(message, AIMessage) else message
    return {"message_id": message.id, **JSON_OBJECT_ADAPTER.validate_python(_convert_message_to_dict(converted))}


def evidence_digest(value: object) -> str:
    """内容指纹只用于复用及核对，不替代原始执行事实。"""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


class ContextEvidenceProjector:
    """按结构保留状态、错误、检查报告和对象位置；大数组/正文明确标记归档。"""

    def __init__(self, *, scope: str, text_limit: int = 1200, completed_call_ids: frozenset[str] = frozenset()) -> None:
        self.scope, self.text_limit = scope, text_limit
        self.completed_call_ids = completed_call_ids
        self._seen: dict[str, str] = {}

    @staticmethod
    def _key(key: str) -> str:
        """超长展示键附摘要避免碰撞，完整键仍在原记录中。"""
        if len(key) <= EvidenceProjectionLimits.MAX_KEY_CHARACTERS:
            return key
        return key[:EvidenceProjectionLimits.MAX_KEY_CHARACTERS] + "…#" + evidence_digest(key)[:12]

    def value(self, value: JsonValue, path: str, depth: int = 0) -> JsonValue:
        """小值原样保留；大值以来源路径/摘要和有界结构替代，绝不宣称完整。"""
        encoded = canonical_json(value)
        if len(encoded) <= self.text_limit:
            return value
        digest = evidence_digest(value)
        reference: JsonObject = {"evidence_path": path, "sha256": digest, "original_characters": len(encoded), "complete": False}
        if digest in self._seen:
            return {**reference, "same_content_as": self._seen[digest]}
        self._seen[digest] = path
        if depth >= EvidenceProjectionLimits.MAX_DEPTH:
            return reference
        if isinstance(value, dict):
            # 控制状态与错误先保留；候选正文不会挤掉后面的检查结论。
            priority = {"status", "error", "code", "message", "outcome", "check_report", "checks", "id", "run_id", "revision", "content_digest"}
            keys = sorted(value, key=lambda key: (key not in priority, key))
            selected = keys[:EvidenceProjectionLimits.MAX_ITEMS]
            return {**reference, "fields": {self._key(key): self.value(value[key], f"{path}.{self._key(key)}", depth + 1) for key in selected},
                    "field_count": len(keys), "omitted_fields": [self._key(key) for key in keys[len(selected):len(selected) + EvidenceProjectionLimits.MAX_ITEMS]]}
        if isinstance(value, list):
            return {**reference, "item_count": len(value),
                    "items": [self.value(item, f"{path}[{index}]", depth + 1) for index, item in enumerate(value[:EvidenceProjectionLimits.MAX_ITEMS])]}
        if isinstance(value, str):
            half = self.text_limit // 2
            return {**reference, "excerpt_start": value[:half], "excerpt_end": value[-half:]}
        return value

    def message(self, message: AnyMessage, index: int) -> AnyMessage:
        """只投影历史AI/工具正文，保持调用ID、状态、消息ID和配对关系。"""
        if message.additional_kwargs.get("managed_projection_limit") == self.text_limit:
            return message
        location = f"conversation_checkpoint:{self.scope}/message:{message.id}" if message.id else f"conversation_checkpoint:{self.scope}/unidentified_message_position:{index}"
        if isinstance(message, ToolMessage):
            location += f"/tool_call:{message.tool_call_id}"
            content: JsonValue = visible_message(message).get("content")
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except (ValueError, TypeError):
                    pass
            projected = self.value(content, location)
            if projected == content:
                return message
            text = canonical_json({"notice": EvidenceProjectionLimits.WARNING, "tool_call_id": message.tool_call_id,
                                   "tool_status": message.status, "risk_markers": [marker for marker in EvidenceProjectionLimits.RISK_MARKERS if marker in message.text], "evidence": projected})
            return message.model_copy(update={"content": text, "additional_kwargs": {**message.additional_kwargs, "managed_projection_limit": self.text_limit}})
        if isinstance(message, AIMessage):
            if any(call["id"] not in self.completed_call_ids for call in message.tool_calls):
                return message
            original: JsonValue = visible_message(message).get("content") or ""
            projected_content = self.value(original, location)
            content = original if projected_content == original else canonical_json(projected_content)
            calls = []
            for call in message.tool_calls:
                arguments = self.value(call["args"], f"{location}/tool_call:{call['id']}/arguments")
                calls.append({**call, "args": arguments})
            return message.model_copy(update={"content": content, "tool_calls": calls,
                "additional_kwargs": {**message.additional_kwargs, "managed_projection_limit": self.text_limit}})
        return message
