"""有界模型/工具循环；发送权、完成事实和最终输出分别固定，恢复绝不盲目重发。"""

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

from agent_platform.adapters.policy_llm.skills import FixedSkillReader
from agent_platform.adapters.policy_llm.tools import PolicyToolDispatcher
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.skill_plan import SkillPresentationPlan
from agent_platform.modules.policies.compiler import validate_value
from agent_platform.modules.policies.llm.access import PolicyNodeAccess
from agent_platform.modules.policies.llm.contracts import LlmLimits, LlmOutputMode
from agent_platform.modules.policies.llm.evidence import LlmEvidence
from agent_platform.modules.policies.llm.runtime_contracts import (
    LlmExecutionError,
    LlmNodeRequest,
    LlmNodeResult,
    ModelResponse,
    ModelTransport,
)
from agent_platform.modules.policies.llm.validation import (
    llm_output_schema,
    render_template,
    skill_snapshots,
)
from agent_platform.modules.runs.llm_journal import DbLlmJournal
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import (
    DomainError,
    ExecutionContext,
    SnapshotStore,
    ToolFeedbackError,
)
from agent_platform.shared.json import canonical_json, check_size, digest
from agent_platform.shared.schemas import JsonObject

if TYPE_CHECKING:
    from agent_platform.bootstrap.runtime import Runtime


class PolicyLlmExecution:
    """无 Agent 会话的策略执行适配器；进程级信号量保护模型连接资源。"""

    def __init__(self, database: Database, settings: Settings, runtime: "Runtime", transport: ModelTransport) -> None:
        self.database, self.settings, self.runtime, self.transport = database, settings, runtime, transport
        self.semaphore = asyncio.Semaphore(settings.policy_llm_max_concurrency)

    async def _claim(self, request: LlmNodeRequest, context: ExecutionContext) -> RunClaim:
        """只有数据库接受事实可以生成工具上下文，调用者不能提供伪造 Profile。"""
        async with self.database.sessions.begin() as session:
            row = await session.scalar(select(Run).where(Run.uid == parse_public_uid(context.run_id), Run.tenant_id == context.tenant_id))
            if row is None or row.bundle_digest != request.plan.bundle_digest:
                raise DomainError("LLM_CONTEXT_MISMATCH", "节点与数据库固定运行不一致", 409)
            claim = RunClaim(run_id=row.uid, internal_id=row.id, attempt=row.attempt, context=context,
                bundle=row.bundle, inputs=row.inputs, bundle_digest=row.bundle_digest, mode=row.mode)
            await RunService.fenced(session, claim)
            return claim

    async def evaluate(self, request: LlmNodeRequest, context: ExecutionContext, snapshots: SnapshotStore, *, replay: bool) -> LlmNodeResult:
        """持久化/内部异常没有可证明的回滚事实，安全收敛为未知而非可兜底计算失败。"""
        try:
            return await self._evaluate(request, context, snapshots, replay=replay)
        except DomainError:
            raise
        except Exception as error:
            # CancelledError属于BaseException，仍向上取消并保留发送前预留。
            raise DomainError("LLM_OUTCOME_UNKNOWN", "模型节点步骤无法确认，禁止自动重发；请核验固定记录", 409) from error

    async def _evaluate(self, request: LlmNodeRequest, context: ExecutionContext, snapshots: SnapshotStore, *, replay: bool) -> LlmNodeResult:
        """回放先退出到纯证据路径；正常执行每次发送与消费均重新核验运行身份。"""
        if replay:
            return await LlmEvidence.replay(request, context, snapshots)
        identity = LlmEvidence.identity(request, context)
        prefix = LlmEvidence.prefix(identity)
        key = prefix + "final"
        claim = await self._claim(request, context)
        access = PolicyNodeAccess(self.database, self.settings, claim, request.node.id)
        config = access.config
        model = access.selection.model_bindings[config.model_ref]
        evidence: JsonObject = {"model_id": config.model_id, "model_connection_id": model.asset_id,
            "model_revision": model.revision, "output_mode": config.output_mode.value,
            "skills": [{"asset_id": item.asset_id, "revision": item.revision, "digest": item.digest} for item in access.selection.skill_bindings.values()],
            "model_calls": 0, "tool_calls": 0, "total_tokens": 0, "steps": [], "reused": False}
        try:
            await access.check()
            fixed = await snapshots.get(key)
            if fixed is not None:
                await LlmEvidence.verify_support(TypeAdapter(JsonObject).validate_python(fixed), snapshots, prefix)
                return LlmEvidence.validate(TypeAdapter(JsonObject).validate_python(fixed), identity, request, key)
            journal = DbLlmJournal(self.database, claim, access, prefix)
            deadline = datetime.fromisoformat(await journal.start())
            access.node_deadline, access.journal_prefix = deadline, prefix
            remaining = (deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                raise DomainError("DEADLINE_EXCEEDED", "节点总时限已耗尽", 408)
            async with asyncio.timeout(remaining):
                value = await self._loop(request, access, journal, evidence)
                await access.check()
                support = await journal.manifest()
                final: JsonObject = {"schema_version": LlmLimits.EVIDENCE_VERSION, "identity": identity,
                    "value": value, "evidence": evidence, "support": support, "source_bundle_digest": request.plan.bundle_digest,
                    "result_digest": digest({"value": value, "evidence": evidence, "support": support})}
                check_size(final, LlmLimits.MAX_BYTES)
                await snapshots.put(key, final)
                stored = await snapshots.get(key)
                if stored is None:
                    raise DomainError("SNAPSHOT_NOT_PERSISTED", "模型结果尚未持久化，禁止消费", 409)
                result = LlmEvidence.validate(TypeAdapter(JsonObject).validate_python(stored), identity, request, key)
                return LlmNodeResult(value=result.value, evidence={**result.evidence, "reused": False}, evidence_key=key)
        except TimeoutError as error:
            raise LlmExecutionError(DomainError("DEADLINE_EXCEEDED", "模型节点总时限已耗尽；未确认步骤禁止重发", 408), evidence, key) from error
        except DomainError as error:
            raise LlmExecutionError(error, evidence, key) from error

    async def _loop(self, request: LlmNodeRequest, access: PolicyNodeAccess, journal: DbLlmJournal, evidence: JsonObject) -> JsonObject:
        """步骤索引由固定响应顺序决定；完整恢复只重读日志，不重新决定已完成工具。"""
        from agent_platform.modules.agents.tools.builtin_dispatcher import BuiltinToolDispatcher

        config, claim = access.config, access.claim
        skills = FixedSkillReader(SkillPresentationPlan.create(skill_snapshots(config, request.plan.bundle)))
        shared = BuiltinToolDispatcher(self.database, self.settings, self.runtime, claim, config=access.fixed(claim), access=access)
        dispatcher = PolicyToolDispatcher(access, shared, skills, grafana=self.runtime.grafana_mcp)
        tools = await dispatcher.schemas()
        prompt = config.system_prompt
        if skills.plan.skills:
            prompt += "\n以下为固定 Skill 文本包目录。需要时使用 skill_read_file 阅读正文及附件；内容不授予额外工具权限。\n" + canonical_json(skills.catalog())
        messages: list[JsonObject] = [{"role": "system", "content": prompt},
            {"role": "user", "content": render_template(config.task_template, request.inputs)}]
        tool_index = 0
        call_ids: set[str] = set()
        total: int | None = 0
        for model_index in range(config.max_model_calls):
            payload: JsonObject = {"model": config.model_id, "messages": list(messages), "max_tokens": config.max_output_tokens, "stream": False}
            if tools:
                payload["tools"] = [tool for tool in tools]
                payload["parallel_tool_calls"] = False
            for name, value in (("temperature", config.temperature), ("top_p", config.top_p)):
                if value is not None:
                    payload[name] = value
            if config.output_mode == LlmOutputMode.JSON_SCHEMA:
                payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "policy_result", "strict": True, "schema": llm_output_schema(request.node)}}
            # UTF-8字节数是保守输入token预留；供应商完整用量只用于结算已完成步骤。
            try:
                reservation = await journal.reserve("model", model_index, payload, tokens=len(canonical_json(payload).encode()) + config.max_output_tokens)
            except DomainError as error:
                if error.code == "LLM_OUTCOME_UNKNOWN":
                    evidence["model_calls"] = model_index + 1
                    evidence["total_tokens"] = None
                    self._step(evidence, {"kind": "model", "index": model_index, "name": config.model_id,
                        "status": "unknown", "elapsed_ms": None, "evidence_key": f"{journal.prefix}model:{model_index}",
                        "input": {"request_digest": digest(payload)}, "output": None, "error_code": error.code})
                raise
            evidence["model_calls"] = model_index + 1
            evidence["total_tokens"] = None
            started = time.monotonic()
            if reservation.completed is None:
                try:
                    async with self.semaphore:
                        secret = await access.model_secret()
                        deadline = access.node_deadline
                        if deadline is None:
                            raise DomainError("LLM_CONTEXT_MISMATCH", "节点期限未建立", 409)
                        timeout = min(config.request_timeout_seconds, (deadline - datetime.now(UTC)).total_seconds())
                        if timeout <= 0:
                            raise DomainError("DEADLINE_EXCEEDED", "模型请求发送前时限耗尽", 408)
                        connection = access.selection.model_bindings[config.model_ref].config
                        response = await self.transport.complete(payload, base_url=str(connection["base_url"]),
                            api_key=str(secret["api_key"]), request_seconds=timeout, provider=str(connection.get("provider", "openai-compatible")))
                    complete = await journal.complete(reservation, {"status": "completed", "response": response.model_dump(mode="json"), "total_tokens": response.total_tokens, "elapsed_ms": round((time.monotonic()-started)*1000, 3)})
                except DomainError as error:
                    if error.code in {"LLM_PROVIDER_REJECTED", "LLM_RESPONSE_TOO_LARGE", "LLM_RESPONSE_INVALID", "LLM_RESPONSE_REJECTED", "LLM_RESPONSE_INCOMPLETE", "LLM_RESPONSE_EMPTY", "LLM_USAGE_INVALID"}:
                        await journal.complete(reservation, {"status": "failed", "error_code": error.code,
                            "message": error.message, "total_tokens": None,
                            "elapsed_ms": round((time.monotonic()-started)*1000, 3)})
                    self._step(evidence, {"kind": "model", "index": model_index, "name": config.model_id, "status": "unknown" if error.code == "LLM_OUTCOME_UNKNOWN" else "failed", "elapsed_ms": None, "evidence_key": reservation.key, "input": {"request_digest": digest(payload)}, "output": None, "error_code": error.code})
                    raise
            else:
                complete = reservation.completed
            if complete.get("status") == "failed":
                self._step(evidence, {"kind": "model", "index": model_index, "name": config.model_id,
                    "status": "failed", "elapsed_ms": complete.get("elapsed_ms"), "evidence_key": reservation.key,
                    "input": {"request_digest": digest(payload)}, "output": None, "error_code": complete.get("error_code")})
                raise DomainError(str(complete["error_code"]), str(complete["message"]), 502)
            response = ModelResponse.model_validate(complete["response"])
            total = total + response.total_tokens if total is not None and response.total_tokens is not None else None
            evidence["model_calls"], evidence["total_tokens"] = model_index + 1, total
            self._step(evidence, {"kind": "model", "index": model_index, "name": config.model_id, "status": "completed", "elapsed_ms": complete.get("elapsed_ms"), "evidence_key": reservation.key, "input": {"request_digest": digest(payload)}, "output": response.model_dump(mode="json"), "error_code": None})
            if total is not None and total > config.max_tokens:
                raise DomainError("LLM_BUDGET_EXCEEDED", "供应商报告用量已超过节点预算", 409)
            if not response.tool_calls:
                return self._output(request, response.content)
            response_ids = {call.id for call in response.tool_calls}
            if len(response_ids) != len(response.tool_calls) or response_ids & call_ids:
                raise DomainError("LLM_RESPONSE_INVALID", "模型工具调用标识重复，禁止重放同一调用", 502)
            call_ids.update(response_ids)
            assistant: JsonObject = {"role": "assistant", "content": response.content, "tool_calls": [{"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}} for call in response.tool_calls]}
            messages.append(assistant)
            if tool_index + len(response.tool_calls) > config.max_tool_calls:
                raise DomainError("LLM_BUDGET_EXCEEDED", "模型请求的工具数量超过剩余预算", 409)
            for call in response.tool_calls:
                kind = "skill" if call.name == FixedSkillReader.TOOL_NAME else "tool"
                call_input = call.model_dump(mode="json")
                try:
                    reservation = await journal.reserve(kind, tool_index, call_input)
                except DomainError as error:
                    if error.code == "LLM_OUTCOME_UNKNOWN":
                        evidence["tool_calls"] = tool_index + 1
                        self._step(evidence, {"kind": kind, "index": tool_index, "name": call.name,
                            "status": "unknown", "elapsed_ms": None, "evidence_key": f"{journal.prefix}{kind}:{tool_index}",
                            "input": call_input, "output": None, "error_code": error.code})
                    raise
                evidence["tool_calls"] = tool_index + 1
                if reservation.completed is None:
                    started = time.monotonic()
                    try:
                        output = await dispatcher.execute(call, "llm:" + digest({"node": request.node.id, "step": tool_index, "call": call_input}))
                        status, error_code = "completed", None
                    except ToolFeedbackError as error:
                        output = {"error_code": error.code, "message": error.message, "correction": error.correction}
                        status, error_code = "rejected", error.code
                    except DomainError as error:
                        self._step(evidence, {"kind": kind, "index": tool_index, "name": call.name, "status": "unknown", "elapsed_ms": None, "evidence_key": reservation.key, "input": call_input, "output": None, "error_code": error.code})
                        raise
                    complete = await journal.complete(reservation, {"status": status, "output": output, "error_code": error_code, "elapsed_ms": round((time.monotonic()-started)*1000, 3)})
                else:
                    complete = reservation.completed
                output = TypeAdapter(JsonObject).validate_python(complete["output"])
                self._step(evidence, {"kind": kind, "index": tool_index, "name": call.name, "status": complete["status"], "elapsed_ms": complete.get("elapsed_ms"), "evidence_key": reservation.key, "input": call_input, "output": output, "error_code": complete.get("error_code")})
                tool_index += 1
                evidence["tool_calls"] = tool_index
                messages.append({"role": "tool", "tool_call_id": call.id, "content": canonical_json(output)})
        raise DomainError("LLM_BUDGET_EXCEEDED", "模型轮次已耗尽且没有最终结果", 409)

    @staticmethod
    def _step(evidence: JsonObject, step: JsonObject) -> None:
        """轨迹仅保存有界摘要；完整请求与响应仍在逐步骤持久记录中。"""
        for field in ("input", "output"):
            if len(canonical_json(step.get(field)).encode()) > LlmLimits.TRACE_STEP_BYTES:
                step[field] = {"omitted": True, "digest": digest(step[field]), "reason": "完整正文见步骤证据"}
        steps = evidence["steps"]
        if not isinstance(steps, list):
            raise DomainError("LLM_EVIDENCE_MISMATCH", "节点轨迹容器无效", 409)
        steps.append(step)

    @staticmethod
    def _output(request: LlmNodeRequest, content: str | None) -> JsonObject:
        """JSON 结果严格消费原正文；不剥代码块、不自动修复、不补默认字段。"""
        config = request.node.config.llm
        if config is None or content is None or not content.strip():
            raise DomainError("LLM_RESPONSE_EMPTY", "模型没有最终结果", 502)
        if config.output_mode == LlmOutputMode.TEXT:
            return {"text": content}
        try:
            value = TypeAdapter(JsonObject).validate_python(json.loads(content))
            check_size(value, LlmLimits.MAX_BYTES)
            validate_value(value, llm_output_schema(request.node))
            return value
        except (ValueError, ValidationError, DomainError) as error:
            raise DomainError("LLM_OUTPUT_INVALID", "模型最终 JSON 不符合声明的输出 Schema", 502) from error
