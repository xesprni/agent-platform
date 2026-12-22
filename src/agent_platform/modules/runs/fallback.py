"""终态事务内的纯兜底选择；固定配置校验失败时保留真实终态，绝不重新取数。

RunService 是唯一写入入口；先通过锁/fencing，再调用本模块，并与投递意图
一起提交。查询只消费 fallback_result，不在读时重新生成。本模块不做外部 I/O。
验证见 test_policy_fallback 与 test_run_fallback。
"""

from dataclasses import dataclass

from pydantic import ValidationError

from agent_platform.modules.policies.compiler import validate_value
from agent_platform.modules.policies.schemas import JsonObject, PolicyBundle
from agent_platform.modules.runs.business_identity import require_business_id
from agent_platform.modules.runs.models import RunStatus
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.execution_errors import FailureOrigin
from agent_platform.shared.json import check_size, digest


@dataclass(frozen=True, kw_only=True)
class FallbackDecision:
    """可信终态上下文；origin 由执行阶段传入，不从错误正文反推。"""

    kind: str
    status: RunStatus
    origin: FailureOrigin
    bundle: JsonObject
    bundle_digest: str
    maximum_bytes: int
    business_id: str | None = None


class RunFallback:
    """在最终失败/超时按版本配置固定结果，并可绑定本次运行的原始业务编号。"""

    @staticmethod
    def select(decision: FallbackDecision) -> JsonObject | None:
        """返回独立对象或 None；坏快照/超预算不阻塞权威终态持久化。"""
        if (
            decision.kind not in {"RULE", "SIMULATION", "REPLAY"}
            or decision.status not in {RunStatus.FAILED, RunStatus.TIMED_OUT}
            or decision.origin not in {FailureOrigin.EXECUTION, FailureOrigin.TIMEOUT}
            or decision.bundle.get("fallback") is None
        ):
            return None
        try:
            if digest(decision.bundle) != decision.bundle_digest:
                return None
            bundle = PolicyBundle.model_validate(decision.bundle)
            if bundle.fallback is None:
                return None
            result = bundle.fallback.result
            if (field := bundle.fallback.business_id_field) is not None:
                result = {**result, field: require_business_id(decision.business_id)}
                validate_value(result, bundle.output_schema)
            check_size(result, decision.maximum_bytes)
            return result
        except (ValidationError, DomainError, ValueError, TypeError, UnicodeError, RecursionError):
            return None
