"""在工作流的统一消息契约与 Anthropic Messages 协议之间转换固定的文本、工具及 JSON Schema。"""

import json
from typing import Any

from pydantic import TypeAdapter

from agent_platform.modules.policies.llm.runtime_contracts import ModelResponse, ModelToolCall
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject


def auth_headers(provider: str, api_key: str) -> dict[str, str]:
    """只向所选协议的端点发送该协议使用的认证头。"""
    if provider == "anthropic":
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {api_key}"}


def request_payload(payload: JsonObject) -> JsonObject:
    """只接受 Workflow 自身生成的消息；不向厂商转发平台内部字段。"""
    messages: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        k: payload[k] for k in ("model", "max_tokens", "temperature", "top_p") if k in payload
    }
    for message in TypeAdapter(list[dict[str, Any]]).validate_python(payload["messages"]):
        role = message["role"]
        if role == "system":
            result["system"] = message["content"]
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message["tool_call_id"],
                "content": message["content"],
            }
            if (
                messages
                and messages[-1]["role"] == "user"
                and isinstance(messages[-1]["content"], list)
            ):
                messages[-1]["content"].append(block)
            else:
                messages.append({"role": "user", "content": [block]})
        elif message.get("tool_calls"):
            blocks = (
                [{"type": "text", "text": message["content"]}] if message.get("content") else []
            )
            for call in message["tool_calls"]:
                function = call["function"]
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": function["name"],
                        "input": json.loads(function["arguments"]),
                    }
                )
            messages.append({"role": "assistant", "content": blocks})
        else:
            messages.append({"role": role, "content": message["content"]})
    result["messages"] = messages
    if raw_tools := payload.get("tools"):
        tools = TypeAdapter(list[dict[str, Any]]).validate_python(raw_tools)
        result["tools"] = [
            {
                "name": tool["function"]["name"],
                "description": tool["function"].get("description", ""),
                "input_schema": tool["function"]["parameters"],
            }
            for tool in tools
        ]
        result["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
    if response_format := payload.get("response_format"):
        schema = TypeAdapter(dict[str, Any]).validate_python(response_format)
        result["output_config"] = {
            "format": {"type": "json_schema", "schema": schema["json_schema"]["schema"]}
        }
    return JSON_OBJECT_ADAPTER.validate_python(result)


def parse_message(raw: JsonObject, request_id: str | None) -> ModelResponse:
    """拒绝截断、未知内容和缺失的消息；保留可验证的工具输入与实际用量。"""
    blocks = raw.get("content")
    if (
        raw.get("type") != "message"
        or raw.get("role") != "assistant"
        or not isinstance(blocks, list)
    ):
        raise DomainError("LLM_RESPONSE_INVALID", "模型未返回有效的 Messages 消息", 502)
    reason = raw.get("stop_reason")
    if reason not in {"end_turn", "tool_use", "stop_sequence"}:
        raise DomainError("LLM_RESPONSE_INCOMPLETE", "模型响应被截断或未正常结束", 502)
    texts = []
    calls = []
    for block in blocks:
        if not isinstance(block, dict):
            raise DomainError("LLM_RESPONSE_INVALID", "模型内容块无效", 502)
        text = block.get("text")
        if block.get("type") == "text" and isinstance(text, str):
            texts.append(text)
        elif block.get("type") == "tool_use" and isinstance(block.get("input"), dict):
            calls.append(
                ModelToolCall.model_validate(
                    {
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "arguments": canonical_json(block["input"]),
                    }
                )
            )
        else:
            raise DomainError("LLM_RESPONSE_INVALID", "模型返回当前节点不能使用的内容块", 502)
    content = "".join(texts) or None
    if bool(calls) != (reason == "tool_use") or len({c.id for c in calls}) != len(calls):
        raise DomainError("LLM_RESPONSE_INVALID", "模型工具调用与结束状态不一致", 502)
    if not calls and not (content or "").strip():
        raise DomainError("LLM_RESPONSE_EMPTY", "模型没有返回有效正文", 502)
    usage = raw.get("usage")
    total = None
    if isinstance(usage, dict) and "input_tokens" in usage and "output_tokens" in usage:
        total = 0
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            count = usage.get(key, 0)
            if type(count) is not int or count < 0:
                raise DomainError("LLM_USAGE_INVALID", "模型报告用量无效", 502)
            total += count
    return ModelResponse(
        content=content, tool_calls=calls, total_tokens=total, request_id=request_id
    )
