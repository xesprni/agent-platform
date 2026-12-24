"""聊天模型 SDK 的异步请求适配：逐次预算、总时限、首 chunk 后禁止重试。

不复制 SDK 的传输/解析代码。每次委托一个关闭 SDK 重试的裸模型，HTTP 池由
Worker 持有；恢复使用已有 AgentRun 计数，未知供应商用量保留预留。
"""

import asyncio
import errno
import socket
import ssl
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, cast

import anthropic
import httpx
import openai
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from pydantic import PrivateAttr

from agent_platform.adapters.agent_runtime.anthropic_model import ManagedAnthropicEndpoint
from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.adapters.agent_runtime.cli_model import CliChat
from agent_platform.adapters.agent_runtime.context_compaction import (
    ContextLimits,
    ContextWindow,
    SummaryRequestTemporaryFailure,
    context_overflow,
    estimated_tokens,
)
from agent_platform.adapters.agent_runtime.event_payloads import (
    EventOutputBuffer,
    EventPayloadSnapshot,
)
from agent_platform.modules.agents.schemas import RequestModelSelection
from agent_platform.modules.agents.usage_contracts import ReportedModelUsage
from agent_platform.modules.agents.usage_models import ModelRequestOutcome
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json


class ModelAttemptPolicy:
    """仅允许明确暂时错误；未知连接原因、取消和业务错误不得重放请求。"""

    RETRY_STATUSES: Final = frozenset({429, 500, 502, 503, 504})
    TEMPORARY_ERRNOS: Final = frozenset(
        {errno.ECONNRESET, errno.ECONNREFUSED, errno.ETIMEDOUT, errno.EPIPE, socket.EAI_AGAIN}
    )
    ENVELOPE_TOKENS: Final = 256

    @classmethod
    def retryable(cls, error: Exception) -> bool:
        """SDK 包装保留异常类型；有限 cause 链只用于明确传输根因。"""
        if isinstance(error, DomainError):
            return False
        if isinstance(error, (openai.APIStatusError, anthropic.APIStatusError)):
            return error.status_code in cls.RETRY_STATUSES
        if isinstance(error, (TimeoutError, openai.APITimeoutError, anthropic.APITimeoutError, httpx.TimeoutException)):
            return True
        if not isinstance(error, (openai.APIConnectionError, anthropic.APIConnectionError, httpx.NetworkError)):
            return False
        cause: BaseException | None = error
        for _ in range(8):
            if isinstance(cause, ssl.SSLError):
                return False
            if isinstance(cause, OSError) and cause.errno in cls.TEMPORARY_ERRNOS:
                return True
            cause = cause.__cause__ if cause else None
        return False

    @staticmethod
    def failure(error: Exception) -> DomainError:
        """不把供应商响应正文、地址和凭据放入公开错误。"""
        if context_overflow(error):
            return DomainError(ContextLimits.OVERFLOW_CODE, "模型上下文超出窗口，需要压缩后重试", 409)
        if isinstance(error, DomainError):
            return error
        if isinstance(error, (TimeoutError, openai.APITimeoutError, anthropic.APITimeoutError, httpx.TimeoutException)):
            return DomainError("AGENT_MODEL_TIMEOUT", "模型请求超过单次时限", 504)
        if (
            isinstance(error, (openai.APIStatusError, anthropic.APIStatusError))
            and error.status_code < 500
            and error.status_code != 429
        ):
            return DomainError("AGENT_MODEL_REJECTED", "模型服务拒绝请求，请检查能力与配置", 502)
        return DomainError("AGENT_MODEL_UNAVAILABLE", "模型请求未完整完成", 502)


@dataclass(kw_only=True)
class ModelAttemptController:
    """一个运行的模型请求依赖；每次调用的流状态和重试次数仅存局部变量。"""

    budget: AgentBudget
    selection: RequestModelSelection
    deadline: datetime | None
    build_model: Callable[[], Awaitable[ChatOpenAI | ManagedAnthropicEndpoint | CliChat]]
    emit: Callable[[str, JsonObject], Awaitable[None]]
    window: ContextWindow | None = None
    purpose: str = "response"
    protect_knowledge: bool = False

    async def _prepare(
        self, messages: list[BaseMessage], stop: list[str] | None, kwargs: dict[str, Any]
    ) -> tuple[ChatOpenAI | ManagedAnthropicEndpoint | CliChat, int, dict[str, Any]]:
        model = await self.build_model()
        payload = model._get_request_payload(messages, stop=stop, **kwargs)
        bound = len(canonical_json(payload).encode()) + ModelAttemptPolicy.ENVELOPE_TOKENS * (
            len(messages) + 2
        )
        limit = self.window.input_limit() if self.window is not None else None
        if limit is not None and estimated_tokens(payload) > limit:
            raise DomainError(ContextLimits.OVERFLOW_CODE, "最终模型载荷需要压缩后再发送", 409)
        return model, bound, payload

    def _timeout(self) -> float | None:
        remaining = AgentBudget.remaining(self.deadline)
        if remaining is not None and remaining <= 0:
            raise DomainError("AGENT_TIME_BUDGET", "Agent 活动时间预算耗尽", 409)
        timeout = self.selection.request_timeout_seconds
        if timeout is None:
            return remaining
        return timeout if remaining is None else min(timeout, remaining)

    async def _retry(self, error: Exception, index: int, emitted: bool) -> None:
        remaining = AgentBudget.remaining(self.deadline)
        if remaining is not None and remaining <= 0:
            raise DomainError("AGENT_TIME_BUDGET", "Agent 活动时间预算耗尽", 409) from error
        if emitted and context_overflow(error):
            raise DomainError("AGENT_MODEL_UNAVAILABLE", "模型流已部分输出，不自动重放", 502) from error
        if self.purpose == "context_summary" and not emitted and ModelAttemptPolicy.retryable(error):
            # 摘要由外层持久三名额统一重试；只有失败账本及事件保存后才到达此处。
            raise SummaryRequestTemporaryFailure(self.selection.retry.backoff_seconds) from error
        if (
            emitted
            or index >= self.selection.retry.max_retries
            or not ModelAttemptPolicy.retryable(error)
        ):
            raise ModelAttemptPolicy.failure(error) from error
        await self.budget.check_model_capacity(output_tokens_bound=self.selection.max_tokens)
        delay = self.selection.retry.backoff_seconds
        if remaining is not None and remaining <= delay:
            raise DomainError("AGENT_TIME_BUDGET", "剩余活动时间不足以重试", 409) from error
        await self.emit(
            "model.retry",
            {"retry_index": index + 1, "error_code": ModelAttemptPolicy.failure(error).code},
        )
        await asyncio.sleep(delay)

    async def generate(
        self, messages: list[BaseMessage], stop: list[str] | None, kwargs: dict[str, Any]
    ) -> ChatResult:
        """一次成功只结算一次；结算或事件失败不作为传输异常重新请求。"""
        for index in range(self.selection.retry.max_retries + 1):
            model, bound, payload = await self._prepare(messages, stop, kwargs)
            self._timeout()
            reservation = await self.budget.reserve_model(bound, output_tokens_bound=self.selection.max_tokens)
            started = time.monotonic()
            await self.emit(
                "model.attempt.started",
                {
                    "call_index": reservation.call_index,
                    "retry_index": index,
                    "reserved_tokens": reservation.tokens,
                    "purpose": self.purpose,
                    "input": EventPayloadSnapshot.capture(payload, private=self.protect_knowledge),
                },
            )
            try:
                async with asyncio.timeout(self._timeout()):
                    result = await model._agenerate(messages, stop=stop, run_manager=None, **kwargs)
            except (asyncio.CancelledError, GeneratorExit):
                await self.budget.finish_model(reservation, ModelRequestOutcome.CANCELLED)
                raise
            except Exception as error:
                outcome = (
                    ModelRequestOutcome.TIMED_OUT
                    if isinstance(
                        error, (TimeoutError, openai.APITimeoutError, anthropic.APITimeoutError, httpx.TimeoutException)
                    )
                    else ModelRequestOutcome.FAILED
                )
                await self.budget.finish_model(reservation, outcome)
                await self.emit(
                    "model.attempt.failed",
                    {
                        "call_index": reservation.call_index,
                        "emitted": False,
                        "error_code": ModelAttemptPolicy.failure(error).code,
                    },
                )
                await self._retry(error, index, False)
                continue
            usages = [
                item.message.usage_metadata
                for item in result.generations
                if isinstance(item.message, AIMessage)
            ]
            actual = (
                sum(item["total_tokens"] for item in usages if item is not None)
                if usages and all(usages)
                else None
            )
            reported = (
                ReportedModelUsage(
                    total_tokens=actual,
                    input_tokens=sum(item["input_tokens"] for item in usages if item is not None),
                    output_tokens=sum(item["output_tokens"] for item in usages if item is not None),
                )
                if actual is not None
                else None
            )
            await self.budget.settle_model(reservation, actual, reported=reported)
            await self.emit(
                "model.attempt.completed",
                {
                    "call_index": reservation.call_index,
                    "usage_known": actual is not None,
                    "reported_tokens": actual,
                    "elapsed_seconds": time.monotonic() - started,
                    "output": EventPayloadSnapshot.capture([item.message for item in result.generations], private=self.protect_knowledge),
                },
            )
            return result
        raise AssertionError("模型尝试必须返回或抛出异常")

    async def stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None,
        manager: AsyncCallbackManagerForLLMRun | None,
        kwargs: dict[str, Any],
    ) -> AsyncGenerator[ChatGenerationChunk, None]:
        """空 role/tool delta 同样锁定不可重试；裸模型不提前向外回调。"""
        for index in range(self.selection.retry.max_retries + 1):
            model, bound, payload = await self._prepare(messages, stop, kwargs)
            self._timeout()
            reservation = await self.budget.reserve_model(bound, output_tokens_bound=self.selection.max_tokens)
            await self.emit(
                "model.attempt.started",
                {
                    "call_index": reservation.call_index,
                    "retry_index": index,
                    "reserved_tokens": reservation.tokens,
                    "purpose": self.purpose,
                    "input": EventPayloadSnapshot.capture(payload, private=self.protect_knowledge),
                },
            )
            emitted = False
            output = EventOutputBuffer(private=self.protect_knowledge)
            actual: int | None = None
            reported: ReportedModelUsage | None = None
            try:
                # 锁定 SDK 实现是 async generator，但注解仅为 AsyncIterator；仅此适配边界补足关闭协议。
                source = cast(
                    AsyncGenerator[ChatGenerationChunk, None],
                    model._astream(messages, stop=stop, run_manager=None, **kwargs),
                )
                async with asyncio.timeout(self._timeout()), aclosing(source) as stream:
                    async for chunk in stream:
                        emitted = True
                        output.append(chunk.message)
                        if isinstance(chunk.message, AIMessage) and chunk.message.usage_metadata:
                            usage = chunk.message.usage_metadata
                            actual = usage["total_tokens"]
                            reported = ReportedModelUsage(
                                total_tokens=actual,
                                input_tokens=usage["input_tokens"],
                                output_tokens=usage["output_tokens"],
                            )
                        if manager:
                            await manager.on_llm_new_token(chunk.text, chunk=chunk)
                        yield chunk
            except (asyncio.CancelledError, GeneratorExit):
                await self.budget.finish_model(reservation, ModelRequestOutcome.CANCELLED)
                raise
            except Exception as error:
                outcome = (
                    ModelRequestOutcome.TIMED_OUT
                    if isinstance(
                        error, (TimeoutError, openai.APITimeoutError, anthropic.APITimeoutError, httpx.TimeoutException)
                    )
                    else ModelRequestOutcome.FAILED
                )
                await self.budget.finish_model(reservation, outcome)
                await self.emit(
                    "model.attempt.failed",
                    {
                        "call_index": reservation.call_index,
                        "emitted": emitted,
                        "output": output.snapshot(),
                        "error_code": ModelAttemptPolicy.failure(error).code,
                    },
                )
                await self._retry(error, index, emitted)
                continue
            await self.budget.settle_model(reservation, actual, reported=reported)
            await self.emit(
                "model.attempt.completed",
                {
                    "call_index": reservation.call_index,
                    "emitted": emitted,
                        "output": output.snapshot(),
                    "usage_known": actual is not None,
                    "reported_tokens": actual,
                },
            )
            return


class _BudgetedRequests:
    """保留 SDK 绑定工具/结构化输出协议，只接管真正异步请求入口。"""

    _attempts: ModelAttemptController

    def configure_attempts(self, attempts: ModelAttemptController) -> None:
        """由 Worker 装配，控制器不是可序列化模型字段。"""
        self._attempts = attempts

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return await self._attempts.generate(messages, stop, kwargs)

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        async with aclosing(self._attempts.stream(messages, stop, run_manager, kwargs)) as stream:
            async for chunk in stream:
                yield chunk

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise DomainError("AGENT_ASYNC_REQUIRED", "受预算管理的模型只允许异步调用", 409)

    def _stream(self, *args: Any, **kwargs: Any) -> Any:
        raise DomainError("AGENT_ASYNC_REQUIRED", "受预算管理的模型只允许异步调用", 409)


class BudgetedChatOpenAI(_BudgetedRequests, ChatOpenAI):
    """Chat Completions 请求使用统一的持久预算。"""

    _attempts: ModelAttemptController = PrivateAttr()


class BudgetedChatAnthropic(_BudgetedRequests, ManagedAnthropicEndpoint):
    """Messages 请求使用同一持久预算，并保留 Anthropic SDK 的工具与流式解析。"""

    _attempts: ModelAttemptController = PrivateAttr()


class BudgetedCliChat(_BudgetedRequests, CliChat):
    """CLI 同样逐次预留预算、记录结果并受 deadline 约束。"""

    _attempts: ModelAttemptController = PrivateAttr()
