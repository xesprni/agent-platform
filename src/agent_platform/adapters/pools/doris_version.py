"""显式 Doris 主版本的低权限握手校验；不改变 SQL 能力或源端账号权限。

仅新物理连接且配置声明版本时调用。@@version_comment 为普通账号可读的
只读系统变量；VERSION() 的 MySQL 兼容值不能证明 Doris 实际主版本。
"""

import re
from enum import StrEnum
from typing import Final

from agent_platform.modules.policies.schemas import DorisMajorVersion
from agent_platform.shared.contracts import DomainError


class DorisVersionCodes(StrEnum):
    """尚未发送业务 SQL 时的确定失败，不能与执行结果未知混淆。"""

    MISMATCH = "DORIS_VERSION_MISMATCH"
    UNVERIFIED = "DORIS_VERSION_UNVERIFIED"


class DorisVersionProtocol:
    """Doris 普通账号版本变量与已实测构建格式，不依赖管理端 SHOW 权限。"""

    QUERY: Final = "SELECT @@version_comment"
    BUILD: Final = re.compile(r"\bDoris version\s+doris-(?P<major>\d+)\.\d+\.\d+\b", re.I)


class DorisVersionError(DomainError):
    """握手后、业务命令前的脱敏版本拒绝；调用方不得将其标记为已发送。"""

    def __init__(self, code: DorisVersionCodes) -> None:
        super().__init__(
            code,
            "连接声明的 Doris 主版本与源端不符，请核对并保存正确修订"
            if code == DorisVersionCodes.MISMATCH
            else "无法核验源端 Doris 主版本，请核对源端版本信息",
        )


def validate_doris_version(comment: object, expected: DorisMajorVersion) -> None:
    """比对服务端固定主版本；不返回构建原文、账号或地址。

    expected 仅接受配置模型已校验的2或4。无法识别返回 DORIS_VERSION_UNVERIFIED，
    主版本不同返回 DORIS_VERSION_MISMATCH；均发生在用户 SQL 派发之前。
    """
    match = DorisVersionProtocol.BUILD.search(comment) if isinstance(comment, str) else None
    if match is None:
        raise DorisVersionError(DorisVersionCodes.UNVERIFIED)
    if int(match["major"]) != expected:
        raise DorisVersionError(DorisVersionCodes.MISMATCH)
