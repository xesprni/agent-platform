"""消息来源、原始字节和接收回执；可信来源与消息业务字段严格分离。"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final


class MessageLimits:
    """原文和元数据预算以字节计，不将超限消息伪装成完整保存。"""

    STORAGE_BYTES: Final = 16 * 1024 * 1024
    MAX_HEADERS: Final = 1000
    MAX_HEADER_KEY_BYTES: Final = 1024
    RETRY_SECONDS: Final = 5
    SUBMIT_EXHAUSTED: Final = "MESSAGE_SUBMIT_EXHAUSTED"


class StorageStatus(StrEnum):
    """旧记录缺少原文与主动拒绝超限分开表达。"""

    AVAILABLE = "AVAILABLE"
    TOO_LARGE = "TOO_LARGE"
    UNAVAILABLE = "UNAVAILABLE"


class MessageRoutingMode(StrEnum):
    """历史单策略与受管理多策略的事实边界，不根据状态猜测。"""

    LEGACY = "LEGACY"
    TRIGGER = "TRIGGER"


class MessageAction(StrEnum):
    """人工操作与最初接受分别保留，不覆盖旧执行。"""

    INITIAL = "INITIAL"
    RETRY = "RETRY"
    REPROCESS = "REPROCESS"
    REPLAY = "REPLAY"


class OperationStatus(StrEnum):
    """ACCEPTED 只表示已接受运行，不等于执行完成。"""

    ACCEPTED = "ACCEPTED"
    FAILED = "FAILED"


@dataclass(frozen=True, kw_only=True)
class InputRecord:
    """broker 原始记录；headers 保留重复键、顺序、null 与空字节。"""

    topic: str
    partition: int
    offset: int
    value: bytes | None
    key: bytes | None = None
    headers: tuple[tuple[str, bytes | None], ...] = ()
    timestamp: int | None = None

    @property
    def payload_size(self) -> int:
        return len(self.value) if self.value is not None else 0

    @property
    def metadata_size(self) -> int:
        return len(self.key or b"") + sum(
            len(key.encode("utf-8")) + len(value or b"") for key, value in self.headers
        )

    @property
    def payload_digest(self) -> str:
        """兼容旧摘要；完整记录摘要额外区分 null 与空字节。"""
        return hashlib.sha256(self.value or b"").hexdigest()

    @property
    def record_digest(self) -> str:
        """长度前缀消除拼接歧义，摘要时不复制大字节正文。"""
        result = hashlib.sha256()

        def update_part(value: bytes | None) -> None:
            result.update(b"N" if value is None else b"B")
            if value is not None:
                result.update(len(value).to_bytes(8, "big"))
                result.update(value)

        for value in (self.value, self.key):
            update_part(value)
        update_part(str(self.timestamp).encode())
        for key, value in self.headers:
            update_part(key.encode("utf-8"))
            update_part(value)
        return result.hexdigest()


@dataclass(frozen=True, kw_only=True)
class MessageSource:
    """入口已认证的固定配置；保存公开范围供人工重试重新校验。"""

    source_id: str
    allowed_scenarios: tuple[str, ...]
    message_max_bytes: int
    storage_max_bytes: int = MessageLimits.STORAGE_BYTES
    subscription_id: int | None = None


@dataclass(frozen=True, kw_only=True)
class ReceiveMessageCommand:
    """已验证来源下的同事务接收参数；身份由独立可信上下文传入。"""

    record: InputRecord
    source: MessageSource
    # 仅限事务内已批量核验来源坐标的接收端，此时由批末统一 flush。
    batch_time: datetime | None = None
