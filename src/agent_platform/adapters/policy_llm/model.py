"""有界 Chat Completions 与 Anthropic Messages 传输；复用进程 HTTP 客户端，SDK 隐式重试为零。"""

import asyncio
import json
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from agent_platform.adapters.policy_llm import anthropic_messages
from agent_platform.modules.policies.llm.contracts import LlmLimits
from agent_platform.modules.policies.llm.runtime_contracts import ModelResponse, ModelToolCall
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.network import pin_resolved_url, validate_resolved_target
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject


class HttpModelTransport:
    """只处理受管理协议，不解析凭据或决定重发。"""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        max_bytes: int = LlmLimits.MAX_BYTES,
        allowed_hosts: tuple[str, ...] = (),
    ) -> None:
        self.client, self.max_bytes, self.allowed_hosts = client, max_bytes, tuple(allowed_hosts)

    async def complete(self, payload: JsonObject, *, base_url: str, api_key: str, request_seconds: float, provider: str = "openai-compatible") -> ModelResponse:
        """普通 HTTP 流读取限制响应体，模型消息不流式交付；所有失败禁止隐式重试。"""
        path = "messages" if provider == "anthropic" else "chat/completions"
        if provider == "anthropic":
            payload = anthropic_messages.request_payload(payload)
        elif provider == "openai" and "max_tokens" in payload:
            payload = {**payload, "max_completion_tokens": payload["max_tokens"]}
            del payload["max_tokens"]
        try:
            async with asyncio.timeout(request_seconds):
                # DNS resolution is part of the request budget. An empty
                # allowlist is an explicit deny-by-default policy, never a
                # signal to skip SSRF validation.
                addresses = await validate_resolved_target(base_url, allowlist=self.allowed_hosts)
                pinned_url, host_header = pin_resolved_url(base_url, addresses)
                request_headers = anthropic_messages.auth_headers(provider, api_key)
                request_headers["Host"] = host_header
                async with self.client.stream("POST", f"{pinned_url.rstrip('/')}/{path}",
                    json=payload, headers=request_headers, timeout=request_seconds, follow_redirects=False,
                    extensions={"sni_hostname": urlsplit(base_url).hostname or ""}) as response:
                    if not response.is_success:
                        raise DomainError("LLM_PROVIDER_REJECTED", f"模型服务拒绝请求（HTTP {response.status_code}）", 502)
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(chunks) + len(chunk) > self.max_bytes:
                            raise DomainError("LLM_RESPONSE_TOO_LARGE", "模型响应超过字节预算", 502)
                        chunks.extend(chunk)
                    raw = JSON_OBJECT_ADAPTER.validate_python(json.loads(chunks))
                    if provider == "anthropic":
                        return anthropic_messages.parse_message(raw, response.headers.get("request-id"))
                    return self._parse(raw, response.headers.get("x-request-id"))
        except (TimeoutError, httpx.TimeoutException, httpx.NetworkError, httpx.ProtocolError) as error:
            raise DomainError("LLM_OUTCOME_UNKNOWN", "模型请求已发送但未获得完整确认，禁止自动重发", 502) from error
        except (ValueError, ValidationError, UnicodeError) as error:
            raise DomainError("LLM_RESPONSE_INVALID", "模型响应不符合受管理协议", 502) from error

    @staticmethod
    def _parse(raw: JsonObject, request_id: str | None) -> ModelResponse:
        choices = raw.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise DomainError("LLM_RESPONSE_INVALID", "模型必须返回一个明确候选", 502)
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict) or message.get("refusal"):
            raise DomainError("LLM_RESPONSE_REJECTED", "模型拒绝生成有效结果", 502)
        reason = choice.get("finish_reason")
        if reason not in {"stop", "tool_calls"}:
            raise DomainError("LLM_RESPONSE_INCOMPLETE", "模型响应被截断或未正常结束", 502)
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            raise DomainError("LLM_RESPONSE_INVALID", "节点只接受模型的文本正文", 502)
        calls: list[ModelToolCall] = []
        raw_calls = message.get("tool_calls", [])
        if not isinstance(raw_calls, list):
            raise DomainError("LLM_RESPONSE_INVALID", "模型工具调用格式无效", 502)
        for call in raw_calls:
            if not isinstance(call, dict) or call.get("type") != "function" or not isinstance(call.get("function"), dict):
                raise DomainError("LLM_RESPONSE_INVALID", "模型工具调用不是具名函数", 502)
            function = JSON_OBJECT_ADAPTER.validate_python(call["function"])
            calls.append(ModelToolCall.model_validate({"id": call.get("id"), "name": function.get("name"), "arguments": function.get("arguments")}))
        if bool(calls) != (reason == "tool_calls") or len({call.id for call in calls}) != len(calls):
            raise DomainError("LLM_RESPONSE_INVALID", "模型工具结束标志或调用标识不一致", 502)
        if not calls and (content is None or not content.strip()):
            raise DomainError("LLM_RESPONSE_EMPTY", "模型没有返回有效正文", 502)
        usage = raw.get("usage")
        total = usage.get("total_tokens") if isinstance(usage, dict) else None
        if total is not None and (type(total) is not int or total < 0):
            raise DomainError("LLM_USAGE_INVALID", "模型报告用量无效", 502)
        return ModelResponse(content=content, tool_calls=calls, total_tokens=total, request_id=request_id)
