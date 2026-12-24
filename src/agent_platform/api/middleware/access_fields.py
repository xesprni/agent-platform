"""访问路径保留有界可定位信息，绝不记录查询串、正文或凭据。"""

import re
from typing import Final
from urllib.parse import unquote


class AccessLogLimits:
    PATH_CHARS: Final = 1024
    SEGMENT_CHARS: Final = 128
    SENSITIVE_SEGMENTS: Final = frozenset(
        {
            "token",
            "password",
            "secret",
            "api-key",
            "api_key",
            "reset-token",
            "email",
            "phone",
            "logins",
        }
    )


def safe_request_path(path: str) -> str:
    """解析一次编码识别敏感片段；控制字符编码，超长片段截断且不当指标标签。"""
    parts = unquote(path).split("/")
    result = []
    redact = False
    for decoded in parts:
        # 代理与路由器可能合并连续分隔符，空段不能消费待脱敏标记。
        if not decoded:
            result.append("")
            continue
        sensitive = (
            redact
            or "@" in decoded
            or bool(re.match(r"(?i)^(?:secret|token|password)[_-]", decoded))
            or bool(re.match(r"^(?:eyJ|agp_|gh[pousr]_|sk-)[A-Za-z0-9_.-]{12,}", decoded))
        )
        value = "[redacted]" if sensitive else decoded[: AccessLogLimits.SEGMENT_CHARS]
        value = "".join(c if ord(c) >= 32 and ord(c) != 127 else f"\\u{ord(c):04x}" for c in value)
        result.append(value)
        redact = decoded.lower() in AccessLogLimits.SENSITIVE_SEGMENTS
    return "/".join(result)[: AccessLogLimits.PATH_CHARS]
