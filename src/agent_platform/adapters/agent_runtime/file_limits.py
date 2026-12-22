"""SDK状态文件与工具写入共用预算，不随单个Skill包上限扩大。"""
from typing import Final


class StateFileLimits:
    """完整已有文件和本次写入参数的JSON上限，单位字节。"""

    MAX_BYTES: Final = 1048576
