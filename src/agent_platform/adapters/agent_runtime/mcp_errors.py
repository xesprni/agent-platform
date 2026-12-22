"""把 SDK 嵌套的传输异常归类为公开诊断，不转发地址、请求头、响应体及底层异常消息。"""

import socket
import ssl

import httpx
from mcp.shared.exceptions import McpError

from agent_platform.shared.contracts import DomainError


def connection_failure(error: Exception, phase: str) -> DomainError:
    """只展开单一原因，混合失败不臆测主因。阶段不代表工具是否已产生远端结果。"""
    while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
        error = error.exceptions[0]
    if isinstance(error, DomainError):
        return error
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status in {httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN}:
            return DomainError(
                "MCP_AUTH_FAILED", f"{phase}被远端拒绝（HTTP {status}），请核对认证和授权", 502
            )
        return DomainError("MCP_HTTP_ERROR", f"{phase}收到远端 HTTP {status}", 502)
    if isinstance(error, httpx.ConnectTimeout):
        return DomainError(
            "MCP_CONNECT_TIMEOUT", f"{phase}连接超时，请检查到 MCP 服务的网络和端口", 504
        )
    if isinstance(error, (TimeoutError, httpx.TimeoutException)) or (
        isinstance(error, McpError) and error.error.code == httpx.codes.REQUEST_TIMEOUT
    ):
        return DomainError("MCP_TIMEOUT", f"{phase}等待远端响应超时", 504)
    if isinstance(error, (httpx.ConnectError, OSError)):
        cause: BaseException | None = error
        # httpx、httpcore 和操作系统之间可能同时使用显式原因与隐式上下文。
        seen: set[int] = set()
        while cause is not None and id(cause) not in seen:
            seen.add(id(cause))
            if isinstance(cause, ssl.SSLError):
                return DomainError(
                    "MCP_TLS_FAILED", f"{phase}的 TLS 握手失败，请核对 CA、证书链与主机名", 502
                )
            if isinstance(cause, socket.gaierror):
                return DomainError("MCP_DNS_FAILED", f"{phase}无法解析 MCP 服务域名", 502)
            if isinstance(cause, ConnectionRefusedError):
                return DomainError(
                    "MCP_CONNECTION_REFUSED", f"{phase}连接被拒绝，请核对服务和端口", 502
                )
            cause = cause.__cause__ or cause.__context__
    return DomainError("MCP_CONNECTION_FAILED", f"{phase}失败，请核对 MCP 服务和连接配置", 502)
