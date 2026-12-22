"""运行结果的公开只读投影；不包含输入、策略正文、trace 或取数证据。"""

from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.policies.traffic import RolloutDecision
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.results import ResultSource, project_run_result
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class PublicRunResult(OrmResponse):
    """跨查询服务和 HTTP 使用同一安全字段集合，历史业务编号可为空。"""

    id: str
    request_id: str
    business_id: str | None
    request_trace_id: str | None
    scenario: str
    kind: str
    mode: str
    policy_id: str | None
    policy_version: int | None
    rollout: RolloutDecision | None = None
    bundle_digest: str
    status: str
    attempt: int
    result: JsonObject | None
    fallback_result: JsonObject | None = None
    effective_result: JsonObject | None = None
    result_source: ResultSource = ResultSource.NONE
    error: JsonObject | None
    created_at: UtcDatetime
    completed_at: UtcDatetime | None
    deadline: UtcDatetime | None


def public_run_result(row: "Run", policy_uid: str | None) -> PublicRunResult:
    """显式投影公开身份；数字主键和内部父键不进入 API 或模型结果。"""
    effective = project_run_result(row.result, row.fallback_result)
    return PublicRunResult(
        id=row.uid,
        request_id=row.request_id,
        business_id=row.business_id,
        request_trace_id=row.request_trace_id,
        scenario=row.scenario,
        kind=row.kind,
        mode=row.mode,
        policy_id=policy_uid,
        policy_version=row.policy_version,
        rollout=RolloutDecision.model_validate(row.rollout_decision) if row.rollout_decision else None,
        bundle_digest=row.bundle_digest,
        status=row.status,
        attempt=row.attempt,
        result=row.result,
        fallback_result=row.fallback_result,
        effective_result=effective.effective_result,
        result_source=effective.result_source,
        error=row.error,
        created_at=row.created_at,
        completed_at=row.completed_at,
        deadline=row.deadline,
    )
