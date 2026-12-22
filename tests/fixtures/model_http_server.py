"""仅测试：固定回复的 OpenAI 兼容协议服务，不是语言模型。

独立启动：.venv/bin/python tests/fixtures/model_http_server.py
监听 127.0.0.1:18081；base_url 为 http://127.0.0.1:18081/v1。
测试 API key 固定为 protocol-test-only，不能用于生产。模型标识见 MODEL_IDS。
服务只对固定协议场景响应，不读取平台数据库，也不会自行生成业务判断。
"""
import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

API_KEY: Final = "protocol-test-only"
FIXED_REPLY: Final = "【固定协议测试回复，非真实模型判断】HTTP 协议、会话持久化与流式传输已执行。" * 10
MODEL_IDS: Final = (
    "protocol-fixed", "protocol-tools", "protocol-structured", "protocol-no-usage",
    "protocol-error", "protocol-slow",
)


class ProtocolServer:
    """独立实例记录请求契约供测试断言，记录里不保存 Authorization。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.app = FastAPI(title="仅测试：固定回复 OpenAI 协议服务")
        self.app.add_api_route("/v1/messages", self.messages, methods=["POST"], response_model=None)
        self.app.add_api_route("/v1/models", self.models, methods=["GET"])
        self.app.add_api_route("/v1/chat/completions", self.completions, methods=["POST"], response_model=None)

    @staticmethod
    def authorized(request: Request) -> bool:
        """公开测试密钥只用于验证真实 HTTP 认证头确实传递。"""
        return request.headers.get("authorization") == f"Bearer {API_KEY}"

    async def models(self, request: Request) -> JSONResponse:
        """与生产连接测试使用的 GET /models 一致。"""
        if not self.authorized(request) and not self.native_auth(request):
            return JSONResponse({"error": {"message": "测试认证失败", "type": "authentication_error"}}, status_code=401)
        return JSONResponse({"object": "list", "data": [
            {"id": item, "object": "model", "created": 0, "owned_by": "protocol-test-fixture"}
            for item in MODEL_IDS]})

    @staticmethod
    def native_auth(request: Request) -> bool:
        """验证原生 Messages 的双头及凭据隔离。"""
        return (request.headers.get("x-api-key") == API_KEY
                and request.headers.get("anthropic-version") == "2023-06-01"
                and "authorization" not in request.headers)

    async def messages(self, request: Request) -> JSONResponse | StreamingResponse:
        """真实 HTTP 边界按 Claude Messages 编码，使用固定测试值。"""
        if not self.native_auth(request):
            return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "fixture"}},
                                status_code=401)
        payload = await request.json()
        self.requests.append(payload)
        if "system" in {m["role"] for m in payload["messages"]} or "response_format" in payload:
            return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "fixture"}},
                                status_code=400)
        names = {tool["name"] for tool in payload.get("tools", [])}
        tool_done = any(isinstance(m.get("content"), list) and any(b["type"] == "tool_result" for b in m["content"])
                        for m in payload["messages"])
        tool = payload["model"] == "protocol-tools" and "rules_list" in names and not tool_done
        text = '{"decision":"review"}' if payload.get("output_config") else FIXED_REPLY
        block = ({"type": "tool_use", "id": "toolu_fixture", "name": "rules_list", "input": {}}
                 if tool else {"type": "text", "text": text})
        message = {"id": "msg_fixture", "type": "message", "role": "assistant", "model": payload["model"],
                   "content": [block], "stop_reason": "tool_use" if tool else "end_turn", "stop_sequence": None,
                   "usage": {"input_tokens": 10, "output_tokens": 5}}
        if not payload.get("stream"):
            return JSONResponse(message)
        def event(kind, **properties):
            return "event: " + kind + "\ndata: " + json.dumps({"type": kind, **properties}) + "\n\n"
        frames = [
            event("message_start", message={**message, "content": [], "stop_reason": None,
                                            "usage": {"input_tokens": 10, "output_tokens": 0}}),
            event("content_block_start", index=0, content_block=block if tool else {"type": "text", "text": ""}),
            event("content_block_delta", index=0, delta={"type": "input_json_delta", "partial_json": "{}"}
                  if tool else {"type": "text_delta", "text": text}),
            event("content_block_stop", index=0),
            event("message_delta", delta={"stop_reason": message["stop_reason"], "stop_sequence": None},
                  usage=message["usage"]),
            event("message_stop"),
        ]
        return StreamingResponse(iter(frames), media_type="text/event-stream")

    async def completions(self, request: Request) -> JSONResponse | StreamingResponse:
        """工具、JSON、错误和超时场景由模型 ID 选择，绝不调用真实供应商。"""
        if not self.authorized(request):
            return JSONResponse({"error": {"message": "测试认证失败", "type": "authentication_error"}}, status_code=401)
        payload = await request.json()
        self.requests.append(payload)
        del self.requests[:-100]
        model = payload.get("model")
        if model not in MODEL_IDS:
            return JSONResponse({"error": {"message": "未知测试模型", "type": "invalid_request_error"}}, status_code=400)
        if model == "protocol-error":
            return JSONResponse({"error": {"message": "fixture-server-error-SENSITIVE", "type": "rate_limit_error", "code": "rate_limit"}}, status_code=429)
        if model == "protocol-slow":
            for _ in range(200):
                if await request.is_disconnected():
                    return JSONResponse({"error": {"message": "测试客户端已断开"}}, status_code=499)
                await asyncio.sleep(0.05)
        message = self.message(payload)
        reason = "tool_calls" if "tool_calls" in message else "stop"
        common = {"id": "chatcmpl-protocol-test", "created": 0, "model": model}
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        if not payload.get("stream"):
            return JSONResponse({**common, "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": reason}], "usage": usage})
        return StreamingResponse(self.events(payload, common, message, reason, usage), media_type="text/event-stream")

    @staticmethod
    def message(payload: dict[str, Any]) -> dict[str, Any]:
        """工具场景先调用只读 rules_list，再返回固定回复；每个用户轮次独立。"""
        messages = payload.get("messages", [])
        last_user = max((index for index, message in enumerate(messages) if message.get("role") == "user"), default=-1)
        has_tool = any(message.get("role") == "tool" for message in messages[last_user + 1:])
        available = {tool["function"]["name"] for tool in payload.get("tools", []) if tool.get("type") == "function"}
        if payload["model"] == "protocol-tools" and "rules_list" in available and not has_tool:
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_protocol_rules_list", "type": "function", "function": {"name": "rules_list", "arguments": "{}"}}]}
        content = '{"decision":"review"}' if payload["model"] == "protocol-structured" else FIXED_REPLY
        return {"role": "assistant", "content": content}

    @staticmethod
    async def events(payload: dict[str, Any], common: dict[str, Any], message: dict[str, Any],
                     reason: str, usage: dict[str, int]) -> AsyncIterator[str]:
        """实际分块 SSE；工具参数也分块，测试 SDK 的增量装配。"""
        def encode(delta: dict[str, Any], finish: str | None = None) -> str:
            return "data: " + json.dumps({**common, "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}, ensure_ascii=False) + "\n\n"

        yield encode({"role": "assistant"})
        if "tool_calls" in message:
            call = message["tool_calls"][0]
            yield encode({"tool_calls": [{"index": 0, "id": call["id"], "type": "function",
                "function": {"name": call["function"]["name"], "arguments": "{"}}]})
            yield encode({"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]})
        else:
            content = message["content"]
            for offset in range(0, len(content), 32):
                yield encode({"content": content[offset:offset + 32]})
                await asyncio.sleep(0.002)
        yield encode({}, reason)
        if payload["model"] != "protocol-no-usage" and payload.get("stream_options", {}).get("include_usage"):
            yield "data: " + json.dumps({**common, "object": "chat.completion.chunk", "choices": [], "usage": usage}) + "\n\n"
        yield "data: [DONE]\n\n"


app = ProtocolServer().app

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=18081, log_level="warning", access_log=False)
