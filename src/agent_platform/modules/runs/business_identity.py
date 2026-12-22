"""策略执行业务编号契约；业务关联与请求幂等、主体身份分别表达。"""

import unicodedata
from enum import StrEnum
from typing import Annotated, Final

from pydantic import AfterValidator, StringConstraints, TypeAdapter, ValidationError

from agent_platform.shared.contracts import DomainError


class BusinessIdLimits:
    """运行关联编号的固定边界；不允许通过请求扩大存储预算。"""

    MAX_LENGTH: Final = 160
    POLICY_RUN_KINDS: Final = frozenset({"RULE", "SIMULATION", "REPLAY"})
    INPUT_RUN_KINDS: Final = frozenset({"RULE", "SIMULATION"})


class BusinessIdErrorCode(StrEnum):
    """执行业务编号及其精确查询的稳定错误码。"""

    REQUIRED = "BUSINESS_ID_REQUIRED"
    INVALID = "BUSINESS_ID_INVALID"
    MISMATCH = "BUSINESS_ID_MISMATCH"
    EVALUATION_NOT_FOUND = "EVALUATION_NOT_FOUND"


def _validate_business_id(value: str) -> str:
    """拒绝不可见边界和控制字符，保留大小写、前导零及原始有效编号。"""
    if value != value.strip() or not value.strip():
        raise ValueError("业务 ID 不能为空或包含首尾空白")
    if any(unicodedata.category(character).startswith("C") for character in value):
        raise ValueError("业务 ID 不能包含控制或不可见格式字符")
    return value


BusinessId = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=BusinessIdLimits.MAX_LENGTH),
    AfterValidator(_validate_business_id),
]

_BUSINESS_ID_ADAPTER = TypeAdapter(BusinessId)


def require_business_id(value: str | None) -> str:
    """返回有效编号；缺失或非法值用稳定业务错误拒绝，不推测其他编号。"""
    if value is None:
        raise DomainError(BusinessIdErrorCode.REQUIRED, "新策略执行必须提供业务 ID", 422)
    try:
        return _BUSINESS_ID_ADAPTER.validate_python(value)
    except ValidationError:
        raise DomainError(BusinessIdErrorCode.INVALID, "业务 ID 格式无效", 422) from None


def resolve_business_id(*, source_business_id: str | None, supplied_business_id: str | None) -> str:
    """回放/重新处理继承源编号；源未知只允许显式补充新运行的关联。

    已知源编号不能被调用者换成另一笔业务。此函数不修改源运行或历史输入，
    只返回新运行应保存的编号，调用方仍须独立校验源读取权限。
    """
    if source_business_id is None:
        return require_business_id(supplied_business_id)
    source = require_business_id(source_business_id)
    if supplied_business_id is not None and require_business_id(supplied_business_id) != source:
        raise DomainError(BusinessIdErrorCode.MISMATCH, "业务 ID 与源运行不一致", 409)
    return source
