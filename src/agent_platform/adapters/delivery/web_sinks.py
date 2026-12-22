"""HTTP 回调与出站 WebSocket 共用固定服务连接；拒绝重定向和不匹配的确认。"""

import asyncio
import json
import ssl
from typing import Any, Final, cast

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from agent_platform.adapters.delivery.sinks import SinkRequest, SinkRetryableUnknown, SinkUncertain
from agent_platform.adapters.pools.registry import PoolResource
from agent_platform.modules.policies.schemas import JsonObject, JsonValue
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json
from agent_platform.shared.network import pin_resolved_url, validate_resolved_target


class FixedWebSocketConnection(connect):
    """客户端不跟随握手重定向，认证头只发往已发布目标。"""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


class WebTarget:
    OMIT_HEADERS: Final = frozenset(
        {"host", "connection", "upgrade", "content-length", "accept-encoding"}
    )

    @staticmethod
    def request(request: SinkRequest, resource: PoolResource | None) -> httpx.Request:
        if resource is None or resource.client is None:
            raise DomainError("OUTPUT_CLIENT_MISMATCH", "外部投递缺少目标服务客户端")
        result = resource.client.build_request("POST", request.output.path or "/")
        origin = resource.client.base_url
        if (result.url.scheme, result.url.host, result.url.port) != (
            origin.scheme,
            origin.host,
            origin.port,
        ):
            raise DomainError("OUTPUT_TARGET_MISMATCH", "投递路径不能切换目标服务")
        result.headers["Idempotency-Key"] = request.event_id
        result.headers["X-Event-ID"] = request.event_id
        return result


class HttpResponseReceipt:
    """有界采集成功响应；正文读取失败不撤销已收到的成功状态，避免重复投递。"""

    BODY_LIMIT_BYTES: Final = 65536
    READ_TIMEOUT_SECONDS: Final = 0.5
    DEADLINE_RESERVE_SECONDS: Final = 0.05
    SENSITIVE_HEADERS: Final = frozenset(
        {"set-cookie", "authorization", "proxy-authorization", "x-api-key"}
    )

    @classmethod
    async def capture(
        cls, response: httpx.Response, event_id: str, remaining_seconds: float
    ) -> JsonObject:
        """保存最多64KiB解压后正文，保留重复响应头，敏感头值脱敏。"""
        headers: list[JsonValue] = [
            {"name": name, "value": "[已隐藏]" if name.lower() in cls.SENSITIVE_HEADERS else value}
            for name, value in response.headers.multi_items()
        ]
        body = bytearray()
        truncated = False
        read_error = False
        budget = min(cls.READ_TIMEOUT_SECONDS, remaining_seconds - cls.DEADLINE_RESERVE_SECONDS)
        if budget <= 0:
            read_error = True
        else:
            try:
                async with asyncio.timeout(budget):
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        remaining = cls.BODY_LIMIT_BYTES - len(body)
                        body.extend(chunk[:remaining])
                        if len(chunk) > remaining:
                            truncated = True
                            break
            except (httpx.TransportError, TimeoutError):
                read_error = True
        encoding = response.encoding or "utf-8"
        try:
            text = body.decode(encoding, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        return {
            "http_status": response.status_code,
            "event_id": event_id,
            "response_headers": headers,
            "response_body": text,
            "response_body_bytes": len(body),
            "response_body_truncated": truncated,
            "response_body_read_error": read_error,
        }


class HttpCallbackSink:
    async def send(self, request: SinkRequest, resource: PoolResource | None = None) -> JsonObject:
        deadline = asyncio.get_running_loop().time() + request.output.timeout_seconds
        prepared = WebTarget.request(request, resource)
        assert resource is not None and resource.client is not None
        try:
            async with asyncio.timeout(request.output.timeout_seconds):
                if resource.allowed_hosts is not None:
                    # Re-resolve immediately before each request. Pool creation
                    # validation alone leaves a DNS-rebinding window.
                    addresses = await validate_resolved_target(
                        str(prepared.url), allowlist=resource.allowed_hosts
                    )
                    pinned_url, host_header = pin_resolved_url(str(prepared.url), addresses)
                else:
                    pinned_url, host_header = str(prepared.url), None
                request_headers = {
                    "Content-Type": "application/json",
                    "Idempotency-Key": request.event_id,
                    "X-Event-ID": request.event_id,
                }
                if host_header is not None:
                    request_headers["Host"] = host_header
                async with resource.client.stream(
                    "POST",
                    pinned_url,
                    content=canonical_json(request.payload).encode(),
                    headers=request_headers,
                    follow_redirects=False,
                    extensions=(
                        {"sni_hostname": prepared.url.host}
                        if host_header is not None
                        else None
                    ),
                ) as response:
                    if 200 <= response.status_code < 300:
                        return await HttpResponseReceipt.capture(
                            response, request.event_id, deadline - asyncio.get_running_loop().time()
                        )
                    if response.status_code == 429:
                        raise DomainError("HTTP_CALLBACK_RETRY", "目标服务暂未确认投递", 503)
                    if response.status_code == 408 or response.status_code >= 500:
                        # The peer may have accepted the request before returning a
                        # timeout/server error. Preserve the unknown outcome.
                        raise SinkUncertain(
                            "HTTP_CALLBACK_UNKNOWN", "目标服务未确认投递，请核验后补投"
                        )
                    raise DomainError("HTTP_CALLBACK_REJECTED", "目标服务拒绝投递", 422)
        except httpx.ConnectTimeout:
            # 尚未拿到响应，HTTP 事件带稳定幂等键，可在总预算内自动重试。
            raise DomainError("HTTP_CALLBACK_TIMEOUT", "目标服务连接超时", 503) from None
        except httpx.TimeoutException:
            # 写入或读取阶段可能已经被目标接收，保留未知事实但允许依赖
            # Idempotency-Key 的 HTTP 目标受控重试。
            raise SinkRetryableUnknown(
                "HTTP_CALLBACK_TIMEOUT", "目标服务响应超时，请等待幂等重试"
            ) from None
        except httpx.ConnectError:
            raise DomainError("HTTP_CALLBACK_UNAVAILABLE", "无法连接目标服务", 503) from None
        except httpx.TransportError:
            raise SinkUncertain(
                "HTTP_CALLBACK_UNKNOWN", "HTTP 回调结果未确认，请核验后补投"
            ) from None


class WebSocketPushSink:
    async def send(self, request: SinkRequest, resource: PoolResource | None = None) -> JsonObject:
        prepared = WebTarget.request(request, resource)
        assert resource is not None and resource.client is not None
        if resource.client.auth is not None:
            flow = resource.client.auth.auth_flow(prepared)
            try:
                prepared = next(flow)
            finally:
                flow.close()
        uri = str(prepared.url.copy_with(scheme="wss" if prepared.url.scheme == "https" else "ws"))
        headers = {
            key: value
            for key, value in prepared.headers.items()
            if key.lower() not in WebTarget.OMIT_HEADERS
            and not key.lower().startswith("sec-websocket-")
        }
        sent = False
        try:
            if resource.allowed_hosts is not None:
                addresses = await asyncio.wait_for(
                    validate_resolved_target(
                        str(prepared.url), allowlist=resource.allowed_hosts
                    ),
                    timeout=request.output.timeout_seconds,
                )
                pinned_url, host_header = pin_resolved_url(str(prepared.url), addresses)
            else:
                pinned_url, host_header = str(prepared.url), None
            parsed_url = httpx.URL(pinned_url).copy_with(
                scheme="wss" if prepared.url.scheme == "https" else "ws"
            )
            # Keep the published hostname in the URI so websockets emits one
            # Host header and TLS retains the original certificate identity.
            # The explicit host below controls only the already-validated dial.
            uri = str(prepared.url.copy_with(scheme=parsed_url.scheme))
            connection_kwargs: dict[str, Any] = {}
            if host_header is not None:
                default_port = 443 if parsed_url.scheme == "wss" else 80
                connection_kwargs.update({"host": parsed_url.host, "port": parsed_url.port or default_port})
                if uri.startswith("wss:"):
                    connection_kwargs["server_hostname"] = prepared.url.host
            websocket_connection = cast(Any, FixedWebSocketConnection)
            async with websocket_connection(
                uri,
                additional_headers=headers,
                proxy=None,
                ssl=(resource.websocket_ssl_context or ssl.create_default_context())
                if uri.startswith("wss:")
                else None,
                max_size=4096,
                max_queue=1,
                ping_interval=None,
                open_timeout=request.output.timeout_seconds,
                close_timeout=1,
                **connection_kwargs,
            ) as socket:
                sent = True
                await socket.send(canonical_json(request.payload))
                confirmation = json.loads(await socket.recv())
                if (
                    not isinstance(confirmation, dict)
                    or confirmation.get("event_id") != request.event_id
                    or confirmation.get("status") != "accepted"
                ):
                    raise SinkUncertain("WEBSOCKET_ACK_UNKNOWN", "WebSocket 缺少对应事件的接收确认")
                return {"event_id": request.event_id, "acknowledged": True}
        except asyncio.CancelledError:
            raise
        except SinkUncertain:
            raise
        except TimeoutError:
            if sent:
                raise SinkUncertain(
                    "WEBSOCKET_TIMEOUT", "WebSocket 响应超时，请核验后补投"
                ) from None
            raise DomainError("WEBSOCKET_TIMEOUT", "WebSocket 握手超时", 503) from None
        except InvalidStatus as error:
            status = error.response.status_code
            raise DomainError(
                "WEBSOCKET_HANDSHAKE_REJECTED",
                "WebSocket 握手被拒绝",
                503 if status >= 500 else 422,
            ) from None
        except DomainError:
            raise
        except Exception:
            if sent:
                raise SinkUncertain(
                    "WEBSOCKET_PUSH_UNKNOWN", "WebSocket 发送结果未确认，请核验后补投"
                ) from None
            raise DomainError("WEBSOCKET_UNAVAILABLE", "无法连接 WebSocket 目标服务", 503) from None
