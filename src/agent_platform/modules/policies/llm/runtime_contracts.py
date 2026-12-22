"""节点模型执行端口；JSON 协议之外不暴露 SDK、HTTP 或 ORM 对象。"""

from dataclasses import dataclass
from typing import Protocol

from pydantic import Field

from agent_platform.modules.policies.compiler import PreparedPlan
from agent_platform.modules.policies.llm.contracts import LlmLimits
from agent_platform.modules.policies.schemas import PolicyNode
from agent_platform.shared.contracts import DomainError, ExecutionContext, SnapshotStore
from agent_platform.shared.schemas import JsonObject, StrictModel


class ModelToolCall(StrictModel):
    """模型声明的一个调用；可信内部回执 ID 由节点和轮次另行派生。"""

    id: str = Field(min_length=1, max_length=LlmLimits.MAX_CALL_ID)
    name: str = Field(min_length=1, max_length=LlmLimits.MAX_TOOL_NAME)
    arguments: str = Field(max_length=LlmLimits.MAX_TOOL_ARGUMENTS)


class ModelResponse(StrictModel):
    """实际响应公开正文与工具调用，缺失用量保留未知。"""

    content: str | None = None
    tool_calls: list[ModelToolCall] = Field(default_factory=list, max_length=LlmLimits.MAX_TOOL_CALLS)
    total_tokens: int | None = Field(default=None, ge=0)
    request_id: str | None = None


class ModelTransport(Protocol):
    """一次物理模型请求；实现不得隐藏重试。"""

    async def complete(self, payload: JsonObject, *, base_url: str, api_key: str, request_seconds: float, provider: str = "openai-compatible") -> ModelResponse:
        """已受管载荷、仅本次有效凭据；网络故障原样标为无法确认。"""
        ...


@dataclass(frozen=True, kw_only=True)
class LlmNodeRequest:
    """固定编译计划、节点与局部输入；身份和快照端口独立注入。"""

    plan: PreparedPlan
    node: PolicyNode
    inputs: JsonObject


@dataclass(frozen=True, kw_only=True)
class LlmNodeResult:
    """只有固定并重读成功的结果可以交给 DAG 后继。"""

    value: JsonObject
    evidence: JsonObject
    evidence_key: str


class LlmNodeExecutor(Protocol):
    """独立运行能力；回放可只安装证据消费端而不初始化网络。"""

    async def evaluate(self, request: LlmNodeRequest, context: ExecutionContext, snapshots: SnapshotStore, *, replay: bool) -> LlmNodeResult:
        """调用一次节点或复用固定结果；错误保留可审计证据。"""
        ...


class LlmExecutionError(DomainError):
    """失败节点的有界已完成步骤，保持原错误码与公开语义。"""

    def __init__(self, error: DomainError, evidence: JsonObject, evidence_key: str) -> None:
        super().__init__(error.code, error.message, error.status_code)
        self.evidence = evidence
        self.evidence_key = evidence_key
