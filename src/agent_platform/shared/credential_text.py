"""事件投影和文件日志共用的认证文本防线。结构化字段仍必须先按用途筛选。"""

import re
from typing import Final


class CredentialPatterns:
    """只匹配通用认证串，不能用于证明任意自由文本无秘密。"""

    AUTH_TEXT: Final = re.compile(r"(?i)\b(Bearer|Basic)\s+[^\s\"'<>]+")
    KEY_TEXT: Final = re.compile(
        r"(?i)(\b(?:api[_-]?key|password|passwd|access[_-]?token|secret)[\"']?\s*[:=]\s*)"
        r"(?:\"(?:\\.|[^\"\\])*(?:\"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^\s,;]+)"
    )


def redact_credential_text(text: str) -> str:
    """在截断前移除通用认证头和赋值语法中的凭据。"""
    clean = CredentialPatterns.AUTH_TEXT.sub(r"\1 [REDACTED]", text)
    return CredentialPatterns.KEY_TEXT.sub(r"\1[REDACTED]", clean)
