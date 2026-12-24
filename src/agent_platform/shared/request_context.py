"""服务端请求关联上下文；禁止将客户端任意 trace 字符串作为可信日志标识。"""

import json
import logging
from contextvars import ContextVar

request_trace_id: ContextVar[str | None] = ContextVar("request_trace_id", default=None)


def write_event(
    logger: logging.Logger, event: str, fields: dict[str, str | int | float | None]
) -> None:
    """只序列化调用方允许清单的安全字段，不接收异常正文或任意业务对象。"""
    payload = {"event": event, **fields}
    logger.info(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        extra={"platform_event": payload},
    )
