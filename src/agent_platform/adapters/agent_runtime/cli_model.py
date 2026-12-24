"""把隔离 CLI 适配到 Deep Agents 的非流式模型，凭据和进程对象不进入 SDK 序列化。"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Self

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from agent_platform.adapters.agent_cli.runtime import CliRuntime, CredentialSource
from agent_platform.adapters.agent_runtime.context_compaction import ContextLimits
from agent_platform.modules.agent_cli.contracts import CliBinding
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


@dataclass(frozen=True, kw_only=True)
class CliEndpoint:
    """单次物理调用读取固定镜像与实时凭据。"""

    runtime: CliRuntime
    binding: CliBinding
    key: CredentialSource = field(repr=False)
    max_tokens: int


class CliChat(BaseChatModel):
    """只投影可见文本和角色。无供应商用量回执时，沿用平台保守预留。"""

    _endpoint: CliEndpoint = PrivateAttr()

    def configure(self, endpoint: CliEndpoint) -> None:
        """模型构造后注入，不把调用参数变成可追踪的公开模型字段。"""
        self._endpoint = endpoint

    @property
    def _llm_type(self) -> str:
        return "agent-cli"

    def bind_tools(self, tools: Sequence[object], **kwargs: object) -> Self:
        """CLI 不支持 SDK 工具协商，拒绝错误装配。"""
        if tools:
            raise DomainError("CLI_TEXT_ONLY", "CLI 连接不允许工具绑定", 409)
        return self

    def _get_request_payload(
        self, messages: list[BaseMessage], **kwargs: object
    ) -> dict[str, object]:
        return {
            "model": self._endpoint.binding.model_id,
            "messages": [{"role": message.type, "text": message.text} for message in messages],
        }

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        raise DomainError("AGENT_ASYNC_REQUIRED", "CLI 仅支持异步调用", 409)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        endpoint = self._endpoint
        # CLI 可能在模型和禁工具策略之前展开文件或执行命令。统一在消息投影之后转义，
        # 历史、摘要及记忆因此走相同路径。额外转义 splitlines 可识别的 Unicode 换行。
        payload = canonical_json(self._get_request_payload(messages))
        prompt = (
            payload.replace("@", r"\u0040")
            .replace("\x85", r"\u0085")
            .replace("\u2028", r"\u2028")
            .replace("\u2029", r"\u2029")
        )
        reply = await endpoint.runtime.complete(endpoint.binding, endpoint.key, prompt)
        # 与上下文估算共用每 token 字节数，原始输出另受进程级硬上限约束。
        if len(reply.encode()) > endpoint.max_tokens * ContextLimits.ESTIMATED_BYTES_PER_TOKEN:
            raise DomainError("CLI_OUTPUT_LIMIT", "CLI 回复超过输出预算，请调整输出上限", 409)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=reply))])
