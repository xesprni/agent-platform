"""输入边界的有界校验定位；不包含输入原文、异常上下文或内部结果。"""

from typing import Final

from pydantic import ValidationError

from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.json import check_size


class InputValidation:
    """供明确的输入schema与纯候选编译入口复用；禁止用于执行后结果解析。"""

    MAX_ISSUES: Final = 8
    MAX_PATH_CHARS: Final = 160

    @staticmethod
    def check_size(value: object, max_bytes: int) -> None:
        """仅验证调用方尚未执行的输入大小；结果/回执/状态必须使用原check_size。"""
        try:
            check_size(value, max_bytes)
        except DomainError as error:
            raise InputRejectedError(error.code, error.message, error.status_code,
                                     correction="缩小本次输入或拆分明确操作，保留已完成工作；不重放已成功调用") from error

    @classmethod
    def rejected(cls, error: ValidationError, *, code: str = "INVALID_TOOL_ARGUMENTS",
                 message: str = "输入字段不符合schema") -> InputRejectedError:
        """仅保留字段路径及标准错误类型，不序列化msg/input/ctx中的原始值。"""
        issues = error.errors(include_input=False, include_context=False, include_url=False)
        hints = [f"{'.'.join(str(part) for part in item['loc'])[:cls.MAX_PATH_CHARS] or '$'} ({item['type']})"
                 for item in issues[:cls.MAX_ISSUES]]
        return InputRejectedError(code, f"{message}：{'；'.join(hints)}（共{len(issues)}项）")
