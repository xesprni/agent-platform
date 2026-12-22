"""JSON 快照规范化与摘要；摘要必须与落库内容一致。"""

import hashlib
import json
from typing import Any

from agent_platform.shared.contracts import DomainError


def canonical_json(value: Any) -> str:
    """拒绝 NaN/Infinity，稳定序列化；输入边界应先完成领域 schema 校验。"""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value: Any) -> str:
    """生成不可变候选和幂等输入的 SHA256。"""
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def check_size(value: Any, maximum: int) -> None:
    """持久快照前限制 UTF-8 字节数，避免无界数据库负载。"""
    if len(canonical_json(value).encode()) > maximum:
        raise DomainError("PAYLOAD_TOO_LARGE", "内容超过允许的快照体积", 413)
