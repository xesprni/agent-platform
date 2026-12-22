"""受连接登记约束的 HTTP JSON 取数；禁重定向、无界下载和隐式环境代理。"""

from __future__ import annotations

import asyncio
import errno
import json
import socket
import ssl
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import JsonValue, RootModel

from agent_platform.adapters.connectors.base import ConnectorResult, FetchRequest, bounded_timeout
from agent_platform.adapters.pools.registry import PoolRegistry
from agent_platform.shared.contracts import DomainError, ExecutionContext


class HTTPFailurePolicy:
    """保守识别可重试源故障；认证、配置、协议及未知故障均须人工修正。"""

    RETRYABLE_STATUSES: Final[frozenset[int]] = frozenset({408, 429, 500, 502, 503, 504})
    RETRYABLE_ERRNOS: Final[frozenset[int]] = frozenset(
        {
            errno.ECONNRESET,
            errno.ECONNREFUSED,
            errno.ECONNABORTED,
            errno.ETIMEDOUT,
            errno.EPIPE,
            errno.ENETDOWN,
            errno.ENETUNREACH,
            errno.EHOSTUNREACH,
        }
    )

    @classmethod
    def temporary_network_error(cls, error: httpx.NetworkError) -> bool:
        """只检查异常类型和操作系统错误码，不根据可能含秘密的异常文本猜测。

        httpx 包装的 ConnectError 也可能是证书错误或永久 DNS 失败，因此不能
        整类重试。因果链中的明确永久错误优先于底层临时码；未知来源保守失败。
        """
        current: BaseException | None = error
        seen: set[int] = set()
        temporary = False
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if isinstance(current, ssl.SSLError):
                return False
            if isinstance(current, socket.gaierror):
                if current.errno != socket.EAI_AGAIN:
                    return False
                temporary = True
            elif isinstance(current, OSError) and current.errno in cls.RETRYABLE_ERRNOS:
                temporary = True
            current = current.__cause__ or current.__context__
        return temporary


class HTTPConnector:
    """复用 httpx 连接池，GET 绑定查询参数，声明只读的 POST 发送 JSON。"""

    def __init__(self, pools: PoolRegistry) -> None:
        self._pools = pools

    async def fetch(self, request: FetchRequest, context: ExecutionContext) -> ConnectorResult:
        """只返回已完整验证 JSON 的响应；超限不能伪装为空结果或部分 JSON。"""
        operation = request.operation
        path = operation.path or ""
        parsed = urlsplit(path)
        if (
            not path.startswith("/")
            or path.startswith("//")
            or parsed.scheme
            or parsed.netloc
            or "\\" in path
        ):
            raise DomainError("INVALID_HTTP_PATH", "操作不能覆盖登记的 HTTP 目标")
        try:
            async with asyncio.timeout(bounded_timeout(context, operation.timeout_seconds)):
                async with self._pools.lease(request.connection, context) as resource:
                    if resource.client is None:
                        raise DomainError("CONNECTOR_KIND_MISMATCH", "HTTP 连接器需要 HTTP 客户端")
                    params: dict[str, str] | None = None
                    if operation.method == "GET":
                        if any(
                            isinstance(value, (dict, list)) for value in request.parameters.values()
                        ):
                            raise DomainError("HTTP_PARAMETER_TYPE", "GET 参数只允许标量")
                        params = {key: str(value) for key, value in request.parameters.items()}
                    async with resource.client.stream(
                        operation.method,
                        path,
                        params=params,
                        json=request.parameters if operation.method == "POST" else None,
                    ) as response:
                        if response.is_redirect:
                            raise DomainError(
                                "HTTP_REDIRECT_FORBIDDEN", "数据源不能重定向到未登记地址"
                            )
                        response.raise_for_status()
                        payload = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(payload) + len(chunk) > operation.max_bytes:
                                raise DomainError("RESULT_TOO_LARGE", "HTTP 响应超过字节上限")
                            payload.extend(chunk)
                        value = RootModel[JsonValue].model_validate(json.loads(payload)).root
                        if not isinstance(value, dict):
                            return ConnectorResult(value={"body": value})
                        return ConnectorResult(value=value)
        except (TimeoutError, httpx.TimeoutException) as error:
            raise DomainError("QUERY_TIMEOUT", "HTTP 数据查询超时", 504) from error
        except httpx.HTTPStatusError as error:
            if error.response.status_code in HTTPFailurePolicy.RETRYABLE_STATUSES:
                raise DomainError("SOURCE_UNAVAILABLE", "HTTP 数据源暂时不可用", 503) from error
            raise DomainError(
                "HTTP_SOURCE_REJECTED", "HTTP 数据源拒绝请求，请检查连接与操作配置"
            ) from error
        except httpx.NetworkError as error:
            if HTTPFailurePolicy.temporary_network_error(error):
                raise DomainError("SOURCE_UNAVAILABLE", "HTTP 数据源网络暂时不可用", 503) from error
            raise DomainError("HTTP_TRANSPORT_ERROR", "HTTP 传输失败，请检查连接配置") from error
        except httpx.HTTPError as error:
            raise DomainError("HTTP_TRANSPORT_ERROR", "HTTP 请求或响应协议无效") from error
        except (ValueError, UnicodeError) as error:
            raise DomainError("INVALID_SOURCE_RESPONSE", "HTTP 响应不是有效 JSON") from error
