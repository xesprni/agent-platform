"""结果事件版本与可消费结果投影；只使用固定运行事实，不读取当前策略。"""

from typing import Final, Literal, TypedDict

from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.results import ResultSource, project_run_result


class ResultEventVersion:
    """事件协议版本独立于策略包版本，未配置兜底的历史协议保持不变。"""

    ORIGINAL: Final = 1
    FALLBACK: Final = 2


class EventIdentity(TypedDict):
    """两个投递通道共用的运行、策略和终态证据。"""

    event_id: str
    result_id: str
    run_id: str
    request_id: str
    tenant_id: str
    scenario: str
    policy_id: str | None
    policy_version: int | None
    bundle_digest: str
    execution_status: str
    error: JsonObject | None


class DeliveryMetadata(EventIdentity):
    """策略投递目标冻结业务编号、来源和投递意图生成时间。"""

    completed_at: str
    business_id: str | None
    source_kind: str
    source_message_id: str | None
    source_run_id: str | None


class KafkaOutboxMetadata(EventIdentity):
    """既有 Kafka 通道使用运行完成时间，兼容无时间的历史记录。"""

    completed_at: str | None


class OriginalResult(TypedDict):
    """未配置兜底时，result 为执行结果。"""

    schema_version: Literal[1]
    result: JsonObject | None


class FallbackResult(TypedDict):
    """配置兜底时，result 为可消费结果，并保留实际执行结果及其来源。"""

    schema_version: Literal[2]
    result: JsonObject | None
    execution_result: JsonObject | None
    result_source: ResultSource


def result_event_fields(
    *, bundle: JsonObject, result: JsonObject | None, fallback_result: JsonObject | None
) -> OriginalResult | FallbackResult:
    """投影固定包对应的结果字段，不修改运行状态、错误或已经冻结的意图。

    v1 的 result 仍为原执行结果。v2 的 result 为可消费结果，并显式携带
    原执行结果和来源。空对象是合法结果，不能按真假值判断兜底是否存在。
    """
    if bundle.get("fallback") is None:
        return {"schema_version": ResultEventVersion.ORIGINAL, "result": result}
    projection = project_run_result(result, fallback_result)
    return {
        "schema_version": ResultEventVersion.FALLBACK,
        "result": projection.effective_result,
        "execution_result": result,
        "result_source": projection.result_source,
    }
