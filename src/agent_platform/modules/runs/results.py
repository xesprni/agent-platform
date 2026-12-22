"""查询与投递共用的结果投影，只读取已持久化事实，不读取策略最新配置。"""

from dataclasses import dataclass
from enum import StrEnum

from agent_platform.modules.policies.schemas import JsonObject


class ResultSource(StrEnum):
    """可消费结果来源与执行成功状态分离；空对象仍然是有效结果。"""

    EXECUTION = "EXECUTION"
    FALLBACK = "FALLBACK"
    NONE = "NONE"


@dataclass(frozen=True, kw_only=True)
class EffectiveRunResult:
    """固定结果的只读投影；调用者不得修改内部 JSON 对象。"""

    effective_result: JsonObject | None
    result_source: ResultSource


def project_run_result(
    result: JsonObject | None, fallback_result: JsonObject | None
) -> EffectiveRunResult:
    """优先使用已落库兜底，未配置或未触发时保留原始执行结果。"""
    if fallback_result is not None:
        return EffectiveRunResult(
            effective_result=fallback_result, result_source=ResultSource.FALLBACK
        )
    return EffectiveRunResult(
        effective_result=result,
        result_source=ResultSource.EXECUTION if result is not None else ResultSource.NONE,
    )
