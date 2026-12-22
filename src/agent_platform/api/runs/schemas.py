"""运行HTTP公开投影；输入与敏感证据由独立权限读取。"""

from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.environment import RuntimeEnvironment
from agent_platform.modules.runs.read_models import PublicRunResult
from agent_platform.shared.read_models import OrmResponse, UtcDatetime


class RunResponse(PublicRunResult):
    """运行状态和业务结果；原始输入/取数/trace 通过独立授权接口。"""


class RunListItemResponse(RunResponse):
    """目录附带同租户策略的当前名称；不改变运行固定版本，关联缺失时为空。"""

    policy_name: str | None = None


class RunGraphResponse(OrmResponse):
    """固定运行图及版本定位；非策略运行 graph 为 null，不暴露 Agent 配置快照。"""

    run_id: str
    graph: JsonObject | None
    bundle_digest: str
    policy_id: str | None
    policy_version: int | None
    candidate_change_id: str | None
    candidate_revision: int | None


class RunAttemptResponse(OrmResponse):
    """领取证据不输出执行 token；environment 为 null 表示历史环境未知。"""

    attempt: int
    status: str
    started_at: UtcDatetime
    ended_at: UtcDatetime | None
    environment: RuntimeEnvironment | None
    failure_evidence: JsonObject | None
