"""模型边界纠正适配：状态更新先由SDK同步checkpoint，随后才开始模型调用。

游标与run_id一起保存，跨轮会话不会误用上轮事件序号；上下文压缩可移除消息，
独立游标仍阻止再次注入。工具批执行期间不存在本中间件节点，因此不会抢断工具。
"""
from collections.abc import Mapping
from typing import Any, NotRequired

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import AgentState
from langchain_core.messages import HumanMessage
from langgraph.runtime import Runtime

from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.runs.schemas import RunClaim


class SteeringState(AgentState):
    """仅由可信中间件更新的SDK执行游标，不来自用户正文或模型工具参数。"""

    steering_run_id: NotRequired[str]
    steering_sequence: NotRequired[int]
    steering_applied_sequence: NotRequired[int]


class SteeringCheckpoint:
    """SDK泛型状态在适配边界解析；缺省和另一轮游标一律从零读取。"""

    @staticmethod
    def cursor(state: Mapping[str, object], run_id: str) -> int:
        sequence = state.get("steering_sequence")
        return sequence if (state.get("steering_run_id") == run_id and isinstance(sequence, int)
                            and not isinstance(sequence, bool) and sequence >= 0) else 0


    @staticmethod
    def applied_cursor(state: Mapping[str, object], run_id: str) -> int:
        sequence = state.get("steering_applied_sequence")
        return sequence if (state.get("steering_run_id") == run_id and isinstance(sequence, int)
                            and not isinstance(sequence, bool) and sequence >= 0) else 0


class AgentSteeringMiddleware(AgentMiddleware[SteeringState]):
    """在下一次模型推理前加入用户纠正；不直接操作SDK saver或外部工具。"""

    state_schema = SteeringState

    def __init__(self, service: AgentSteeringService, claim: RunClaim) -> None:
        self.service, self.claim = service, claim

    async def abefore_model(self, state: SteeringState, runtime: Runtime) -> dict[str, Any] | None:
        sequence = SteeringCheckpoint.cursor(state, self.claim.run_id)
        pending = await self.service.pending(self.claim, sequence)
        applied = SteeringCheckpoint.applied_cursor(state, self.claim.run_id)
        return {"messages": [HumanMessage(id=item.message_id, content=item.content) for item in pending.inputs],
                "steering_run_id": self.claim.run_id, "steering_sequence": pending.observed_sequence,
                "steering_applied_sequence": pending.inputs[-1].sequence if pending.inputs else applied}
