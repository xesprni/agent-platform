"""原始事件的有界输入/输出投影；不记录认证材料或供应商内部推理。

快照用于当前运行所有者的诊断，不替代原始业务消息、SQL回执或checkpoint。
结构化秘密字段和常见认证串脱敏；无法识别任意自然语言中自定义的秘密。
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage
from pydantic import JsonValue

from agent_platform.modules.knowledge.resources import KnowledgeTool
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.json import canonical_json


class EventPayloadLimits:
    """单个输入或输出快照的诊断上限，不改变实际执行返回量。"""

    MAX_BYTES: Final = 16384
    MAX_STRING: Final = 4096
    MAX_KEY: Final = 128
    MAX_NODES: Final = 256
    MAX_DEPTH: Final = 10
    MAX_ITEMS: Final = 64
    MAX_STREAM_CHARACTERS: Final = 16384
    REDACTED: Final = "[REDACTED]"
    SECRET_KEYS: Final = frozenset({
        "password", "passwd", "pwd", "apikey", "authorization", "proxyauthorization",
        "credential", "credentials", "secret", "secretkey", "token", "accesstoken",
        "refreshtoken", "cookie", "setcookie", "headers", "privatekey",
        "reasoning", "reasoningcontent", "reasoningdetails", "thinking", "signature",
    })
    PRIVATE_BLOCKS: Final = frozenset({"reasoning", "thinking", "redacted_thinking"})
    AUTH_TEXT: Final = re.compile(r"(?i)\b(Bearer|Basic)\s+[^\s\"'<>]+")
    KEY_TEXT: Final = re.compile(
        r"(?i)(\b(?:api[_-]?key|password|passwd|access[_-]?token|secret)[\"']?\s*[:=]\s*)"
        r"(?:\"(?:\\.|[^\"\\])*(?:\"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^\s,;]+)"
    )


@dataclass
class _Projection:
    remaining: int = EventPayloadLimits.MAX_NODES
    truncated: bool = False
    redacted: bool = False
    knowledge: bool = False

    def value(self, value: object, depth: int = 0) -> JsonValue:
        if self.remaining <= 0 or depth > EventPayloadLimits.MAX_DEPTH:
            self.truncated = True
            return "[TRUNCATED]"
        self.remaining -= 1
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else None
        if isinstance(value, str):
            # 先脱敏再裁剪，避免留下被裁断的认证串前缀。
            clean = EventPayloadLimits.AUTH_TEXT.sub(r"\1 [REDACTED]", value)
            clean = EventPayloadLimits.KEY_TEXT.sub(r"\1[REDACTED]", clean)
            self.redacted |= clean != value
            self.truncated |= len(clean) > EventPayloadLimits.MAX_STRING
            prefix = clean[:EventPayloadLimits.MAX_STRING]
            # 第三方JSON允许孤立surrogate；诊断投影不能因此终止业务调用。
            safe = prefix.encode("utf-8", errors="replace").decode("utf-8")
            self.truncated |= safe != prefix
            return safe
        if isinstance(value, BaseMessage):
            if value.name in KnowledgeTool:
                self.knowledge = True
            fields: dict[str, object] = {"role": value.type, "content": value.content}
            if isinstance(value, AIMessage):
                fields["tool_calls"] = value.tool_calls
            if isinstance(value, AIMessageChunk):
                fields["tool_call_chunks"] = value.tool_call_chunks
            if isinstance(value, ToolMessage):
                fields.update(tool_call_id=value.tool_call_id, status=value.status)
            return self.value(fields, depth + 1)
        if isinstance(value, Mapping):
            if isinstance(value.get("name"), str) and value.get("name") in KnowledgeTool:
                self.knowledge = True
            block_type = value.get("type")
            if isinstance(block_type, str) and block_type in EventPayloadLimits.PRIVATE_BLOCKS:
                self.redacted = True
                return EventPayloadLimits.REDACTED
            result: JsonObject = {}
            for index, (key, item) in enumerate(value.items()):
                if index >= EventPayloadLimits.MAX_ITEMS or self.remaining <= 0:
                    self.truncated = True
                    break
                if not isinstance(key, str):
                    self.truncated = True
                    continue
                normalized = re.sub(r"[^a-z]", "", key.lower())
                projected_key = key[:EventPayloadLimits.MAX_KEY].encode(
                    "utf-8", errors="replace"
                ).decode("utf-8")
                self.truncated |= projected_key != key
                if normalized in EventPayloadLimits.SECRET_KEYS:
                    result[projected_key] = EventPayloadLimits.REDACTED
                    self.redacted = True
                else:
                    result[projected_key] = self.value(item, depth + 1)
            return result
        if isinstance(value, (list, tuple)):
            result_list: list[JsonValue] = []
            for index, item in enumerate(value):
                if index >= EventPayloadLimits.MAX_ITEMS or self.remaining <= 0:
                    self.truncated = True
                    break
                result_list.append(self.value(item, depth + 1))
            return result_list
        # 不调用repr/str：SDK对象或异常的表示可能含凭据和供应商正文。
        self.truncated = True
        return "[UNSUPPORTED]"


class EventPayloadSnapshot:
    """一次调用的安全诊断投影；截断不改变原对象，不用于重放执行。"""

    @staticmethod
    def capture(value: object, *, private: bool = False) -> JsonObject:
        """返回最多16KiB的JSON快照，包含显式截断/脱敏事实。"""
        projection = _Projection()
        # 传输协议可能拆散调用与返回，且后续普通文本可直接复述知识。只遮蔽快照，
        # 不改 SDK 消息、预算和工具参数。历史消息即使缺失工具名也由绑定范围保护。
        data = None if private else projection.value(value)
        if private or projection.knowledge:
            data = EventPayloadLimits.REDACTED
            projection.redacted = True
        encoded = canonical_json(data).encode()
        if len(encoded) > EventPayloadLimits.MAX_BYTES // 2:
            # 外层字符串转义最多约翻倍，保留封装元数据空间。
            data = encoded[:EventPayloadLimits.MAX_BYTES // 4].decode(errors="ignore")
            projection.truncated = True
        return {"data": data, "truncated": projection.truncated,
                "redacted": projection.redacted, "max_bytes": EventPayloadLimits.MAX_BYTES}


class EventOutputBuffer:
    """先有界拼接公开输出再脱敏，防止凭据跨chunk时逐片脱敏失效。"""

    def __init__(self, *, private: bool = False) -> None:
        self._private = private
        self._content = ""
        self._calls: dict[int, dict[str, str]] = {}
        self._characters = 0
        self._truncated = False
        self._redacted = False

    def _keep(self, text: str) -> str:
        remaining = max(0, EventPayloadLimits.MAX_STREAM_CHARACTERS - self._characters)
        self._truncated |= len(text) > remaining
        kept = text[:remaining]
        self._characters += len(kept)
        return kept

    def append(self, message: BaseMessage) -> None:
        """最多保留16K字符；不保存SDK隐藏推理，达到上限不阻断usage统计。"""
        if self._truncated or self._private:
            return
        if isinstance(message.content, str):
            self._content += self._keep(message.content)
        else:
            for block in message.content[:EventPayloadLimits.MAX_ITEMS]:
                if isinstance(block, str):
                    self._content += self._keep(block)
                elif isinstance(block, dict) and block.get("type") == "text":
                    text = block.get("text")
                    if isinstance(text, str):
                        self._content += self._keep(text)
                else:
                    self._redacted = True
            self._truncated |= len(message.content) > EventPayloadLimits.MAX_ITEMS
        if isinstance(message, AIMessageChunk):
            self._truncated |= len(message.tool_call_chunks) > EventPayloadLimits.MAX_ITEMS
            for chunk in message.tool_call_chunks[:EventPayloadLimits.MAX_ITEMS]:
                index = chunk.get("index") or 0
                if index not in self._calls:
                    if len(self._calls) >= EventPayloadLimits.MAX_ITEMS:
                        self._truncated = True
                        break
                    self._calls[index] = {"id": "", "name": "", "arguments": ""}
                call = self._calls[index]
                for source, target in (("id", "id"), ("name", "name"), ("args", "arguments")):
                    part = chunk.get(source)
                    if isinstance(part, str):
                        call[target] += self._keep(part)

    def snapshot(self) -> JsonObject:
        """返回已观察到的输出；失败时亦可显示，不能据此宣称完整完成。"""
        result = EventPayloadSnapshot.capture({"content": self._content,
                                              "tool_calls": list(self._calls.values())}, private=self._private)
        result["truncated"] = result["truncated"] is True or self._truncated
        result["redacted"] = result["redacted"] is True or self._redacted
        return result
