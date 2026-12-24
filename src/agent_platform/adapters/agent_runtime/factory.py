"""DeepAgents 装配：真实模型、受限状态文件、统一预算与人工中断。"""
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final, Literal, cast
from urllib.parse import urlsplit

import anthropic
import httpx
import httpx2
from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import (
    AgentState,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
)
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from langgraph.constants import TAG_NOSTREAM
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import SecretStr

from agent_platform.adapters.agent_cli.runtime import CliRuntime
from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
from agent_platform.adapters.agent_runtime.anthropic_model import ManagedAnthropicEndpoint
from agent_platform.adapters.agent_runtime.budget import AgentBudget
from agent_platform.adapters.agent_runtime.cli_model import CliChat, CliEndpoint
from agent_platform.adapters.agent_runtime.context_compaction import (
    CompactionJournal,
    ContextCompactor,
    ContextLimits,
    ContextWindow,
    context_overflow,
    estimated_tokens,
)
from agent_platform.adapters.agent_runtime.context_projection import (
    evidence_digest,
    visible_message,
)
from agent_platform.adapters.agent_runtime.event_payloads import EventPayloadSnapshot
from agent_platform.adapters.agent_runtime.file_limits import StateFileLimits
from agent_platform.adapters.agent_runtime.knowledge import KnowledgeTool
from agent_platform.adapters.agent_runtime.managed_filesystem import ManagedFilesystemMiddleware
from agent_platform.adapters.agent_runtime.model_attempts import (
    BudgetedChatAnthropic,
    BudgetedChatOpenAI,
    BudgetedCliChat,
    ModelAttemptController,
)
from agent_platform.adapters.agent_runtime.persistence import AgentPersistenceFactory
from agent_platform.adapters.agent_runtime.steering import (
    AgentSteeringMiddleware,
    SteeringCheckpoint,
)
from agent_platform.adapters.agent_runtime.tool_errors import RecoverableToolErrors
from agent_platform.modules.agent_cli.contracts import CliBinding, CliLimits
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.execution_policy import AgentExecutionPolicy
from agent_platform.modules.agents.model_limits import ModelRequestLimits
from agent_platform.modules.agents.prompt_renderer import PromptContext, PromptRenderer
from agent_platform.modules.agents.schemas import AgentConfig, ModelCapabilities
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.agents.steering import AgentSteeringService
from agent_platform.modules.agents.usage_models import ModelRequestOutcome
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import canonical_json, check_size
from agent_platform.shared.network import pin_resolved_url, validate_resolved_target
from agent_platform.shared.observability.agent import ToolCallMetrics
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JSON_OBJECT_LIST_ADAPTER

FileToolName = Literal["ls", "read_file", "write_file", "edit_file", "glob", "grep"]


class RuntimeLimits:
    """状态文件只允许显式目录；文件字节/调用都受运行预算约束。"""

    FILE_TOOLS: Final[frozenset[FileToolName]] = frozenset({"ls", "read_file", "write_file", "edit_file", "glob", "grep"})
    WRITABLE_TOOLS: Final[frozenset[FileToolName]] = frozenset({"write_file", "edit_file"})
    MAX_TOOL_BYTES: Final = StateFileLimits.MAX_BYTES
    MESSAGE_ENVELOPE_TOKENS: Final = 256
    RESPONSE_SCHEMA_NAME: Final = "AgentResponse"

    @classmethod
    def file_tools(cls, config: AgentConfig) -> frozenset[FileToolName]:
        """只读同时裁剪模型目录与入口白名单；旧版本保留原文件能力。"""
        if config.workspace and config.workspace.mode == "read_only":
            return cls.FILE_TOOLS - cls.WRITABLE_TOOLS
        return cls.FILE_TOOLS


class ManagedSummarySlot(AgentMiddleware):
    """替换SDK裸摘要；实际压缩由GuardedExecution通过受管网关及持久预算执行。"""

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"


class DisabledFilesystem(AgentMiddleware):
    """CLI 纯文本模式替换整个槽位。锁定 SDK 强制文件中间件含 read_file，不能传空列表。"""

    @property
    def name(self) -> str:
        return "FilesystemMiddleware"


class DisabledSubagents(AgentMiddleware):
    """替换默认子 Agent 中间件，不注册 task 或后台执行能力。"""

    @property
    def name(self) -> str:
        return "SubAgentMiddleware"


class ModelGateway:
    """共享本轮 HTTP 传输，每次模型请求重新验证身份和取当前密钥。"""

    def __init__(self, access: RuntimeAssetAccess, claim: RunClaim, config: AgentConfig,
                 client: httpx.AsyncClient, model_override: BaseChatModel | None = None,
                 native_client: httpx2.AsyncClient | None = None,
                 pins: dict[str, tuple[str, ...]] | None = None, *, cli: CliRuntime | None = None) -> None:
        self.cli = cli
        self.access, self.claim, self.config, self.client = access, claim, config, client
        # 仅测试注入模型传输；生产装配不传此值，图、工具和持久化始终是真实实现。
        self.model_override = model_override
        self.native_client = native_client
        self.pins = pins
        self._pinned_model_endpoint: tuple[str, str] | None = None

    @property
    def managed_attempts(self) -> bool:
        """生产 v3 在物理请求层计数；测试传输替身仍使用逻辑调用计数。"""
        return self.model_override is None

    async def model(self, budget: AgentBudget | None = None, *, purpose: str = "response") -> BaseChatModel:
        """根据固定连接协议装配模型，SDK 重试关闭，网络时间由父运行 deadline 约束。"""
        ModelRequestLimits.require(self.config, self.access.settings)
        secret = await self.access.credential(self.config.model.connection_id, "model", capability=self.config.model.model_id)
        if self.model_override is not None:
            return self.model_override
        await self._pin_model_endpoint()
        if budget is None:
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "v3 模型请求缺少预算装配", 409)
        async def build() -> ChatOpenAI | ManagedAnthropicEndpoint | CliChat:
            ModelRequestLimits.require(self.config, self.access.settings)
            current = await self.access.credential(self.config.model.connection_id, "model", capability=self.config.model.model_id)
            await self._pin_model_endpoint()
            return self._raw_model(current)
        conversations = ConversationService(self.access.database, self.access.settings)
        async def emit(kind: str, payload: JsonObject) -> None:
            await conversations.append_event(self.claim, kind, payload)
        managed = self._raw_model(secret, managed=True)
        if not isinstance(managed, (BudgetedChatOpenAI, BudgetedChatAnthropic, BudgetedCliChat)):
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "模型请求适配器装配失败", 409)
        managed.configure_attempts(ModelAttemptController(budget=budget, selection=self.config.model,
            deadline=self.claim.context.deadline, protect_knowledge=bool(self.config.tools.knowledge_base_ids), build_model=build, emit=emit, window=self.window(), purpose=purpose))
        return managed

    async def _pin_model_endpoint(self) -> None:
        """Resolve and pin the model endpoint before constructing its SDK client."""
        connection = JSON_OBJECT_ADAPTER.validate_python(self.claim.bundle["model"])
        if connection.get("provider") == CliLimits.PROVIDER:
            return
        base_url = str(connection["base_url"])
        addresses = await validate_resolved_target(
            base_url, allowlist=self.access.settings.outbound_host_allowlist
        )
        self._pinned_model_endpoint = pin_resolved_url(base_url, addresses)
        if self.pins is not None:
            self.pins[(urlsplit(base_url).hostname or "").lower().rstrip(".")] = addresses

    def window(self) -> ContextWindow:
        """只读取接受时固定的能力声明，不拿当前模型配置覆盖旧运行。"""
        connection = JSON_OBJECT_ADAPTER.validate_python(self.claim.bundle["model"])
        overrides = connection.get("model_capabilities", {})
        capability = overrides.get(self.config.model.model_id) if isinstance(overrides, dict) else None
        selected = ModelCapabilities.model_validate(capability or connection.get("capabilities", {}))
        return ContextWindow(input_budget=self.config.memory.context_token_budget,
                             context_window=selected.context_window, output_tokens=self.config.model.max_tokens)

    async def summarize(self, messages: list[BaseMessage], budget: AgentBudget) -> str:
        """摘要独立限制输出，仍走相同权限/物理请求账本；不向用户流泄漏摘要内容。"""
        window = self.window().context_window
        output = min(self.config.model.max_tokens, ContextLimits.SUMMARY_OUTPUT_TOKENS,
                     window // ContextLimits.SUMMARY_WINDOW_DIVISOR if window is not None else ContextLimits.SUMMARY_OUTPUT_TOKENS)
        config = self.config.model_copy(update={
            "model": self.config.model.model_copy(update={"max_tokens": output, "streaming": False,
                "retry": self.config.model.retry.model_copy(update={"max_retries": 0})}),
            "memory": self.config.memory.model_copy(update={"context_token_budget": None}),
        })
        gateway = ModelGateway(
            self.access,
            self.claim,
            config,
            self.client,
            self.model_override,
            self.native_client,
            self.pins,
            cli=self.cli,
        )
        model = await gateway.model(budget, purpose="context_summary")
        if gateway.managed_attempts:
            response = await model.ainvoke(messages, config={"tags": [TAG_NOSTREAM]})
        else:
            bound = len(canonical_json([visible_message(item) for item in messages]).encode())
            reservation = await budget.reserve_model(bound, output_tokens_bound=output)
            try:
                response = await model.ainvoke(messages, config={"tags": [TAG_NOSTREAM]})
            except BaseException as error:
                await budget.finish_model(reservation, ModelRequestOutcome.CANCELLED
                                          if isinstance(error, asyncio.CancelledError) else ModelRequestOutcome.FAILED)
                raise
            usage = response.usage_metadata if isinstance(response, AIMessage) else None
            await budget.settle_model(reservation, usage["total_tokens"] if usage else None)
        return response.text

    def _raw_model(self, secret: JsonObject, *, managed: bool = False) -> ChatOpenAI | ManagedAnthropicEndpoint | CliChat:
        connection = JSON_OBJECT_ADAPTER.validate_python(self.claim.bundle["model"])
        if connection.get("provider") == CliLimits.PROVIDER:
            binding = CliBinding.model_validate(connection["binding"])
            if self.cli is None or binding.model_id != self.config.model.model_id:
                raise DomainError("CLI_CONFIG", "CLI 装配或模型绑定无效", 409)
            model = (BudgetedCliChat if managed else CliChat)(disable_streaming=True, cache=False)
            async def live_credential() -> str:
                # 物理调用前沿用快照和当前权限交集，不将长期凭据捕获在模型对象中。
                current = await self.access.credential(
                    self.config.model.connection_id, "model", capability=binding.model_id
                )
                return str(current.get(binding.auth_mode.value) or "")

            model.configure(CliEndpoint(runtime=self.cli, binding=binding, key=live_credential,
                max_tokens=self.config.model.max_tokens))
            return model
        if connection.get("provider") == "anthropic":
            if self.native_client is None:
                raise DomainError("AGENT_CONFIG_INCOMPLETE", "原生模型客户端未装配", 409)
            # SDK 自行追加 /v1/messages，资产中保存的是版本化 API 根路径。
            endpoint = str((self._pinned_model_endpoint or (str(connection["base_url"]), ""))[0]).rstrip("/").removesuffix("/v1")
            original_host = (self._pinned_model_endpoint or (str(connection["base_url"]), ""))[1]
            native_class = BudgetedChatAnthropic if managed else ManagedAnthropicEndpoint
            native = native_class(model=self.config.model.model_id, api_key=SecretStr(str(secret["api_key"])),
                base_url=endpoint, max_retries=0, max_tokens=self.config.model.max_tokens,
                temperature=self.config.model.temperature, top_p=self.config.model.top_p,
                streaming=self.config.model.streaming, stream_usage=True, cache=False)
            native.use_endpoint(anthropic.AsyncAnthropic(api_key=str(secret["api_key"]), base_url=endpoint,
                webhook_key="", max_retries=0, default_headers={"anthropic-version": "2023-06-01", "Host": original_host},
                timeout=self.config.model.request_timeout_seconds, http_client=self.native_client))
            return native
        model_class = BudgetedChatOpenAI if managed else ChatOpenAI
        # 显式None传给OpenAI SDK，覆盖共享HTTP客户端的默认单请求时限。
        timeout = self.config.model.request_timeout_seconds
        original_host = (self._pinned_model_endpoint or (str(connection["base_url"]), ""))[1]
        pinned_base_url = (self._pinned_model_endpoint or (str(connection["base_url"]), ""))[0]
        return model_class(model=self.config.model.model_id, api_key=SecretStr(str(secret["api_key"])),
            base_url=pinned_base_url, default_headers={"Host": original_host}, use_responses_api=False, max_retries=0,
            max_tokens=self.config.model.max_tokens, temperature=self.config.model.temperature,
            top_p=self.config.model.top_p, streaming=self.config.model.streaming, stream_usage=True,
            http_async_client=self.client, timeout=timeout, cache=False)



class GuardedExecution(AgentMiddleware):
    """SDK 边界允许其泛型 Any；平台参数仍经 JsonObject 和具名 schema 校验。"""

    def __init__(self, *, gateway: ModelGateway, budget: AgentBudget, conversations: ConversationService,
                 claim: RunClaim, allowed_tools: frozenset[str], concurrency: int, metrics: MetricsRecorder | None = None,
                 steering: AgentSteeringService | None = None, compaction_journal: CompactionJournal | None = None) -> None:
        self.gateway, self.budget, self.conversations = gateway, budget, conversations
        self.claim, self.allowed_tools = claim, allowed_tools
        self.semaphore = asyncio.Semaphore(concurrency)
        self.tool_metrics = ToolCallMetrics(metrics)
        self.steering = steering
        self.compaction_journal = compaction_journal
        self._steering_acknowledged = 0

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse | ExtendedModelResponse:
        """过滤 SDK 默认能力，预留完整输入与输出预算后才调用远端。"""
        if self.steering is not None:
            applied_sequence = SteeringCheckpoint.applied_cursor(request.state, self.claim.run_id)
            if applied_sequence > self._steering_acknowledged:
                await self.steering.acknowledge(self.claim, applied_sequence)
                self._steering_acknowledged = applied_sequence
        context = PromptContext(thread_id=str(self.claim.inputs.get("thread_id", "")),
                                policy_id=str(self.claim.inputs["policy_id"]) if self.claim.inputs.get("policy_id") else None, scenario=self.gateway.config.basic.scenario if self.gateway.config.basic else "general")
        examples = PromptRenderer.examples(self.gateway.config, context)
        if examples:
            prefix = [(HumanMessage if item["role"] == "user" else AIMessage)(content=str(item["content"]),
                id=f"prompt-example:{index}", additional_kwargs={"managed_prompt_example": True}) for index, item in enumerate(examples)]
            request = request.override(messages=[*prefix, *request.messages])
        tools = [item for item in request.tools if self._name(item) in self.allowed_tools
                 and AgentExecutionPolicy.allows(self.claim, self._name(item))]
        async def emit(kind: str, payload: JsonObject) -> None:
            await self.conversations.append_event(self.claim, kind, payload)
        async def summarize(messages: list[BaseMessage]) -> str:
            return await self.gateway.summarize(messages, self.budget)
        window = self.gateway.window()
        compactor = ContextCompactor(window=window, summarize=summarize, emit=emit,
            journal=self.compaction_journal, scope=str(self.claim.inputs.get("thread_id", "current")),
            temporary_retry_limit=min(self.gateway.config.model.retry.max_retries, ContextLimits.MAX_SUMMARY_REQUESTS - 1))
        messages: list[AnyMessage] = list(request.messages)
        changed = False
        steering_update: dict[str, Any] = {}
        steering_cursor = SteeringCheckpoint.cursor(request.state, self.claim.run_id) if self.steering is not None else 0
        force = False
        rejected_payloads: set[str] = set()
        for index in range(ContextLimits.MAX_COMPACTIONS + 1):
            payload = {"messages": [visible_message(item) for item in messages],
                       "system": request.system_message.model_dump(mode="json") if request.system_message else None,
                       "tools": [convert_to_openai_tool(item) for item in tools],
                       "response_schema": self.gateway.config.prompt.output_schema, "skills": self.claim.bundle.get("skills", [])}
            limit = window.input_limit()
            if force or (limit is not None and estimated_tokens(payload) > limit):
                if index >= ContextLimits.MAX_COMPACTIONS:
                    raise DomainError("AGENT_CONTEXT_UNCOMPRESSIBLE", "多次压缩后仍无法容纳当前输入，请调整输入或模型窗口", 409)
                static = estimated_tokens({key: value for key, value in payload.items() if key != "messages"})
                # 未声明总窗口时只收缩被拒的消息部分，不能把8192假定为模型总窗口。
                target = int((limit - static) * ContextLimits.SUMMARY_INPUT_RATIO) if limit is not None else int(
                    estimated_tokens(payload["messages"]) * ContextLimits.SUMMARY_INPUT_RATIO)
                messages = await compactor.compact(messages, input_target=target,
                    maximum_input=limit - static if limit is not None else None)
                changed = True
                force = False
                payload["messages"] = [visible_message(item) for item in messages]
                if limit is not None and estimated_tokens(payload) > limit:
                    raise DomainError("AGENT_CONTEXT_UNCOMPRESSIBLE", "压缩后完整模型载荷仍超过窗口，保留用户原文并停止重复压缩", 409)
            # 摘要可能耗时；真正主推理前再次读取纠正，但必须等待真实响应checkpoint后才能ack。
            if self.steering is not None:
                pending = await self.steering.pending(self.claim, steering_cursor)
                steering_cursor = pending.observed_sequence
                if pending.inputs:
                    existing_ids = {message.id for message in messages}
                    messages.extend(HumanMessage(id=item.message_id, content=item.content) for item in pending.inputs if item.message_id not in existing_ids)
                    steering_update = {"steering_run_id": self.claim.run_id, "steering_sequence": pending.observed_sequence,
                        "steering_applied_sequence": pending.inputs[-1].sequence}
                    changed = True
                    payload["messages"] = [visible_message(item) for item in messages]
                    if limit is not None and estimated_tokens(payload) > limit:
                        force = True
                        continue
            payload_digest = evidence_digest(payload)
            if payload_digest in rejected_payloads:
                raise DomainError("AGENT_CONTEXT_UNCOMPRESSIBLE", "供应商已拒绝同一模型载荷，不重复摘要或发送", 409)
            try:
                response = await self._invoke_model(request.override(messages=messages, tools=tools), handler)
            except Exception as error:
                if not context_overflow(error):
                    raise
                rejected_payloads.add(payload_digest)
                force = True
                continue
            if changed:
                return ExtendedModelResponse(model_response=response, command=Command(update={
                    "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *[item for item in messages if not item.additional_kwargs.get("managed_prompt_example")], *response.result], **steering_update}))
            return response
        raise DomainError("AGENT_CONTEXT_UNCOMPRESSIBLE", "模型窗口仍不足以容纳当前请求", 409)

    async def aafter_model(self, state: AgentState, runtime: Runtime) -> None:
        """真实模型结果及纠正游标已由SDK同步checkpoint后，再确认压缩期间收到的纠正。"""
        if self.steering is not None:
            sequence = SteeringCheckpoint.applied_cursor(state, self.claim.run_id)
            if sequence > self._steering_acknowledged:
                await self.steering.acknowledge(self.claim, sequence)
                self._steering_acknowledged = sequence

    async def _invoke_model(self, request: ModelRequest,
                            handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        """测试替身和生产物理调用都保持预留计数，压缩恢复不能跳过预算。"""
        tools = request.tools
        if self.gateway.managed_attempts:
            model = await self.gateway.model(self.budget)
            return await handler(request.override(tools=tools, model=model))
        payload = {"messages": [visible_message(message) for message in request.messages],
                   "system": request.system_message.model_dump(mode="json") if request.system_message else None,
                   "tools": [convert_to_openai_tool(item) for item in tools],
                   "response_schema": self.gateway.config.prompt.output_schema}
        # UTF-8 字节数保守估算 token 上界；不声称是供应商实际计费。
        # SkillsMiddleware 位于 SDK 尾部；其动态目录未在本 request 中展开，
        # 因此预留固定 Skill 全文的字节上界，防止目录提示逃出预算。
        skills_bound = len(canonical_json(self.claim.bundle.get("skills", [])).encode())
        bound = (len(canonical_json(payload).encode()) + skills_bound
                 + RuntimeLimits.MESSAGE_ENVELOPE_TOKENS * (len(request.messages) + 2))
        reservation = await self.budget.reserve_model(bound)
        private = bool(self.gateway.config.tools.knowledge_base_ids) or any(name in KnowledgeTool for name in self.allowed_tools)
        await self.conversations.append_event(self.claim, "model.attempt.started", {
            "call_index": reservation.call_index, "reserved_tokens": reservation.tokens,
            "input": EventPayloadSnapshot.capture(payload, private=private)})
        try:
            model = await self.gateway.model(self.budget)
            response = await handler(request.override(tools=tools, model=model))
        except BaseException as error:
            await self.budget.finish_model(reservation, ModelRequestOutcome.CANCELLED
                                           if isinstance(error, asyncio.CancelledError) else ModelRequestOutcome.FAILED)
            raise
        usages = [message.usage_metadata for message in response.result if isinstance(message, AIMessage)]
        actual = sum(item["total_tokens"] for item in usages if item is not None) if usages and all(usages) else None
        await self.budget.settle_model(reservation, actual)
        await self.conversations.append_event(self.claim, "model.attempt.completed", {
            "call_index": reservation.call_index, "output": EventPayloadSnapshot.capture(response.result, private=private)})
        return response

    @staticmethod
    def _name(tool: BaseTool | dict[str, Any]) -> str:
        return tool.name if isinstance(tool, BaseTool) else str(tool.get("name", ""))

    async def execute_tool_call(self, request: ToolCallRequest,
                             handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]) -> ToolMessage | Command[Any]:
        """由受管文件槽位调用一次，包围 SDK 提前拒绝；不再注册内层同名 hook。"""
        with self.tool_metrics.call(request.tool_call["name"]) as observation:
            result = await self._tool_call(request, handler)
            if self._tool_status(result, request.runtime.tool_call_id) == "error":
                observation.mark_error()
            return result

    async def _tool_call(self, request: ToolCallRequest,
                         handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]) -> ToolMessage | Command[Any]:
        """受权工具执行核心；外层负责无敏感内容的有界指标。"""
        name = request.tool_call["name"]
        AgentExecutionPolicy.require(self.claim, name)
        if name not in self.allowed_tools:
            raise DomainError("AGENT_TOOL_DENIED", "工具不在运行白名单中", 403)
        async with self.semaphore:
            await self.gateway.access.authorize()
            await self.budget.reserve_tool()
            identifier = request.runtime.tool_call_id
            await self.conversations.append_event(self.claim, "tool.started", {"name": name, "tool_call_id": identifier,
                "input": EventPayloadSnapshot.capture({} if name in KnowledgeTool else request.tool_call["args"])})
            try:
                if name in RuntimeLimits.FILE_TOOLS:
                    if name not in RuntimeLimits.file_tools(self.gateway.config):
                        raise DomainError("AGENT_FILE_DENIED", "当前工作区为只读模式", 403)
                    self._file_access(name, request.tool_call["args"])
                    if name in RuntimeLimits.WRITABLE_TOOLS:
                        # 既有状态损坏/超限不能归咎于新参数；只有新增输入预算可反馈。
                        check_size(request.state.get("files", {}), RuntimeLimits.MAX_TOOL_BYTES)
                        InputValidation.check_size({"existing": request.state.get("files", {}), "change": request.tool_call["args"]}, RuntimeLimits.MAX_TOOL_BYTES)
                result = await handler(request)
            except Exception as error:
                recovered = RecoverableToolErrors.message(error, name=name, tool_call_id=identifier or "")
                if recovered is None:
                    raise
                result = recovered
            await self.gateway.access.authorize()
            # 知识工具只在 SDK 中使用结果，诊断事件与业务审计均不复制提问和正文。
            evidence: object = result
            if name in KnowledgeTool:
                evidence = {}
            elif not isinstance(result, ToolMessage):
                evidence = result.update.get("messages", []) if isinstance(result.update, dict) else []
            await self.conversations.append_event(self.claim, "tool.completed", {"name": name, "tool_call_id": identifier,
                "output": EventPayloadSnapshot.capture(evidence),
                "status": self._tool_status(result, identifier)})
            return result

    @staticmethod
    def _tool_status(result: ToolMessage | Command[Any], identifier: str | None) -> str:
        """SDK 文件操作可返回携带消息的 Command，错误状态不能被伪装成完成。"""
        if isinstance(result, ToolMessage):
            return result.status
        if isinstance(result.update, dict):
            messages = result.update.get("messages", [])
            if isinstance(messages, list):
                matching = [message for message in messages if isinstance(message, ToolMessage)
                            and message.tool_call_id == identifier]
                if any(message.status == "error" for message in matching):
                    return "error"
        return "completed"

    @staticmethod
    def _file_access(name: str, arguments: dict[str, Any]) -> None:
        path = arguments.get("file_path", arguments.get("path", "/"))
        if not isinstance(path, str) or ".." in path.split("/") or "\x00" in path:
            raise InputRejectedError("AGENT_FILE_DENIED", "文件路径无效，本次未访问文件", 403,
                correction="使用不含目录穿越或空字符的有效路径；只允许写入 /workspace/，Skill 目录只读。不要原样重试。")
        if name in RuntimeLimits.WRITABLE_TOOLS and not path.startswith("/workspace/"):
            raise DomainError("AGENT_FILE_DENIED", "只能写入本会话的 /workspace 草稿目录", 403)
        InputValidation.check_size(arguments, RuntimeLimits.MAX_TOOL_BYTES)


@dataclass(frozen=True, kw_only=True)
class AgentBuild:
    """图装配输入，业务配置与 SDK 对象在此适配层汇合。"""

    claim: RunClaim
    config: AgentConfig
    tools: list[BaseTool]
    interrupt_tools: frozenset[str]
    middleware: GuardedExecution
    model: BaseChatModel


class AgentFactory:
    """固定 SDK 版本中的按名称 middleware 替换有回归测试保护。"""

    def __init__(self, persistence: AgentPersistenceFactory) -> None:
        self.persistence = persistence

    def create(self, build: AgentBuild) -> Any:
        """返回 SDK 图；SDK 泛型仅留在本适配边界，不进入业务 API。"""
        if self.persistence.checkpointer is None or self.persistence.store is None:
            raise DomainError("AGENT_PERSISTENCE_CLOSED", "Agent 持久化尚未打开", 503)
        backend = StateBackend()
        sources = (
            SkillPresentationPlan.create(
                JSON_OBJECT_LIST_ADAPTER.validate_python(build.claim.bundle.get("skills", []))
            ).sources
            if build.middleware.allowed_tools
            else None
        )
        filesystem = (
            DisabledFilesystem()
            if not build.middleware.allowed_tools
            else cast(
                AgentMiddleware,
                ManagedFilesystemMiddleware(
                    backend=backend,
                    tools=sorted(RuntimeLimits.file_tools(build.config)),
                    guard=build.middleware.execute_tool_call,
                ),
            )
        )
        return create_deep_agent(model=build.model, tools=build.tools,
            system_prompt=build.config.prompt.system_prompt,
            backend=backend, checkpointer=self.persistence.checkpointer, store=self.persistence.store,
            skills=sources or None,
            middleware=[filesystem, ManagedSummarySlot(), DisabledSubagents(),
                        *([cast(AgentMiddleware, AgentSteeringMiddleware(build.middleware.steering, build.claim))]
                          if build.middleware.steering is not None else []), build.middleware],
            interrupt_on={name: {"allowed_decisions": ["approve", "reject"]} for name in build.interrupt_tools},
            # SDK 要求 title 作为协议 Schema 名；这是非语义元数据，不修改持久 Profile。
            response_format=ProviderStrategy({**build.config.prompt.output_schema, "title": RuntimeLimits.RESPONSE_SCHEMA_NAME})
            if build.config.prompt.output_schema is not None else None)
