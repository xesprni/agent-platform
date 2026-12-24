"""历史工具网关：实时授权、有界证据、原子回执与固定子回放。"""

import asyncio
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.models import AgentToolReceipt
from agent_platform.modules.agents.schemas import AgentConfig, AgentPolicyContext
from agent_platform.modules.agents.tool_contracts import ToolConfiguration
from agent_platform.modules.agents.tools.execution_access import (
    AgentToolAccess,
    ToolExecutionAccess,
    tool_configuration,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.history.access import AgentHistoryAccess
from agent_platform.modules.history.contracts import (
    HistoryAccessScope,
    HistoryLimits,
    HistoryListQuery,
    HistoryPage,
    HistoryReplayQuery,
    HistoryTrace,
    HistoryTraceQuery,
)
from agent_platform.modules.history.query import HistoryQueryService
from agent_platform.modules.history.report_contracts import ReportQuery
from agent_platform.modules.history.report_projection import ReportFactProjection
from agent_platform.modules.history.reports import HistoryReportService, ReportSaveCommand
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, RunStatus
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import RunClaim, RunOrigin
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, InputRejectedError, ToolFeedbackError
from agent_platform.shared.input_validation import InputValidation
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER

HISTORY_TOOL_SCHEMAS: dict[str, type[BaseModel]] = {
    "history.list": HistoryListQuery,
    "history.trace": HistoryTraceQuery,
    "history.replay": HistoryReplayQuery,
    "history.report": ReportQuery,
}


class HistoryReceiptStatus(StrEnum):
    """COMPLETED 表示回放已终结并提交工具回执，不等同规则评估成功。"""

    PENDING = "PENDING"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True, kw_only=True)
class HistoryToolCall:
    """原始参数摘要固定幂等身份；可信 config 不来自工具 JSON。"""

    name: str
    arguments: HistoryListQuery | HistoryTraceQuery | HistoryReplayQuery | ReportQuery
    tool_call_id: str
    input_digest: str
    config: AgentConfig | ToolConfiguration


class AgentHistoryGateway:
    """复用历史服务和 ReplayService，不复制 Runner、不开放无界批量操作。

    工厂负责统一工具预算；网关额外验证固定 Profile、当前身份/Profile、父 fence。
    同一 run 行锁序列化接受回执，计算阶段释放事务，完成时再次校验授权。
    """

    def __init__(
        self, database: Database, settings: Settings, *, metrics: MetricsRecorder | None = None,
        access: ToolExecutionAccess | None = None,
    ) -> None:
        self.execution_access = access or AgentToolAccess()
        self.database = database
        self.settings = settings
        self.replay = ReplayService(database, settings, metrics=metrics)

    async def run(
        self,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        claim: RunClaim,
        config: AgentConfig | ToolConfiguration,
    ) -> JsonObject:
        """入口与规则工具相同；只有明确注册、固定配置允许的工具可以执行。"""
        config = tool_configuration(config)
        fixed = self.execution_access.fixed(claim)
        if (
            name not in HISTORY_TOOL_SCHEMAS
            or name not in fixed.tools.builtin
            or name not in config.tools.builtin
        ):
            raise DomainError("TOOL_NOT_ALLOWED", "当前 Profile 未开放此历史工具", 403)
        if not tool_call_id or len(tool_call_id) > HistoryLimits.MAX_TOOL_CALL_ID_CHARS:
            raise DomainError("INVALID_TOOL_CALL_ID", "工具调用标识缺失或过长")
        InputValidation.check_size(arguments, self.settings.payload_max_bytes)
        try:
            parsed = HISTORY_TOOL_SCHEMAS[name].model_validate(arguments)
        except ValidationError as error:
            raise InputValidation.rejected(error, message="历史工具参数不符合 schema") from None
        if not isinstance(parsed, (HistoryListQuery, HistoryTraceQuery, ReportQuery)):
            raise DomainError("TOOL_NOT_ALLOWED", "历史工具未实现", 403)
        call = HistoryToolCall(
            name=name,
            arguments=parsed,
            tool_call_id=tool_call_id,
            input_digest=digest({"name": name, "arguments": arguments}),
            config=fixed,
        )
        if isinstance(parsed, ReportQuery):
            return await self._report(call, claim, parsed)
        async with self.database.sessions.begin() as session:
            actor, scope = await self._authorize(session, call, claim)
            receipt = await self._receipt(session, call, claim)
            if receipt and receipt.result.get("receipt_status") != HistoryReceiptStatus.PENDING:
                return receipt.result
            if isinstance(parsed, HistoryReplayQuery):
                if receipt:
                    child_id = str(receipt.result["run_id"])
                else:
                    try:
                        child = await self.replay.accept(
                            session,
                            ReplayCommand(
                                source_run_id=parsed.run_id,
                                business_id=parsed.business_id,
                                candidate_change_id=parsed.candidate_change_id,
                                expected_candidate_revision=parsed.expected_candidate_revision,
                                expected_candidate_digest=parsed.expected_candidate_digest,
                                idempotency_key=digest({"parent": claim.run_id, "call": tool_call_id}),
                            ),
                            actor,
                            agent=True,
                            origin=RunOrigin(run_id=claim.run_id),
                        )
                    except DomainError as error:
                        # 只在新子运行接受失败时核实模型选择的候选是否缺失；
                        # 不扩大NOT_FOUND白名单，也不为正常回放增加一次查询。
                        if error.code == "NOT_FOUND":
                            await self._reject_missing_candidate(session, call, claim, actor)
                        raise
                    await self.execution_access.child_accepted(session, claim, child)
                    child_id = child.uid
                    # 编译可跨过父租约/截止时间；最终复核失败会连同子Run一起回滚。
                    await self._revalidate(session, call, claim)
                    self._save(
                        session,
                        call,
                        claim,
                        {
                            "receipt_status": HistoryReceiptStatus.PENDING,
                            "run_id": child_id,
                        },
                    )
            else:
                service = HistoryQueryService(session)
                output: HistoryPage | HistoryTrace
                if isinstance(parsed, HistoryListQuery):
                    output = await service.list(parsed, actor, scope)
                else:
                    output = await service.trace(parsed, actor, scope)
                result = output.model_dump(mode="json")
                # 查询有界不等于瞬时完成，不能以调用开始时的fence提交迟到回执。
                await self._revalidate(session, call, claim)
                self._save(session, call, claim, result)
                return result
        # 固定子运行与 PENDING 已原子持久化；重试只执行该 ID，绝不重新选候选。
        try:
            report = await self.replay.execute(child_id, actor)
            result = JSON_OBJECT_ADAPTER.validate_python(
                {
                    **report,
                    "receipt_status": HistoryReceiptStatus.COMPLETED,
                }
            )
            async with self.database.sessions.begin() as session:
                await self._revalidate(session, call, claim)
                receipt = await self._receipt(session, call, claim)
                if receipt is None:
                    raise DomainError("TOOL_RECEIPT_MISSING", "历史回放回执缺失", 409)
                if result.get("status") not in TERMINAL_STATUSES:
                    raise DomainError(
                        "REPLAY_IN_PROGRESS", "固定回放仍在执行，请稍后恢复同一调用", 409
                    )
                if result.get("status") == RunStatus.CANCELLED:
                    raise DomainError(
                        "REPLAY_CANCELLED", "固定回放已取消，不能提交成功工具回执", 409
                    )
                check_size(result, self.settings.payload_max_bytes)
                receipt.result = result
            return result
        except asyncio.CancelledError:
            await self.replay.runs.cancel(child_id, actor)
            raise

    async def _reject_missing_candidate(
        self, session: AsyncSession, call: HistoryToolCall, claim: RunClaim, actor: Actor
    ) -> None:
        """仅核实新回放的自由候选输入；固定候选缺失仍是运行完整性错误。"""
        query = call.arguments
        if not isinstance(query, HistoryReplayQuery) or not query.candidate_change_id:
            return
        raw = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
        if raw and AgentPolicyContext.model_validate(raw).change_id == query.candidate_change_id:
            return
        try:
            await RuleService(session, self.settings, autocommit=False).get(query.candidate_change_id, actor)
        except DomainError as error:
            if error.code != "NOT_FOUND":
                raise
            raise InputRejectedError(
                error.code, "指定回放候选不存在或不可见", error.status_code,
                correction="本次未接受新回放。核对同策略授权候选与修订；不要更换固定会话绑定或重做源业务。",
            ) from error

    async def _report(
        self, call: HistoryToolCall, claim: RunClaim, query: ReportQuery
    ) -> JsonObject:
        """计算阶段不持有父锁；最终报告/工具回执必须在同一实时fence事务提交。"""
        async with self.database.sessions.begin() as session:
            actor, scope = await self._authorize(session, call, claim)
            receipt = await self._receipt(session, call, claim)
            if receipt:
                return receipt.result
        service = HistoryReportService(self.database)
        statistics = await service.calculate(query, actor, scope)
        async with self.database.sessions.begin() as session:
            actor, _ = await self._revalidate(session, call, claim)
            receipt = await self._receipt(session, call, claim)
            if receipt:
                return receipt.result
            document = await service.save(
                session,
                ReportSaveCommand(
                    query=query,
                    request_key=digest({"parent": claim.run_id, "call": call.tool_call_id}),
                    parent_run_id=claim.run_id,
                    statistics=statistics,
                ),
                actor,
            )
            result = document.model_dump(mode="json")
            self._save(session, call, claim, result)
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.fenced(session, claim)
            return result

    async def _authorize(
        self, session: AsyncSession, call: HistoryToolCall, claim: RunClaim
    ) -> tuple[Actor, HistoryAccessScope]:
        """缓存与迟到回放结果均先执行同一授权路径，不能由旧回执恢复已撤销能力。"""
        from agent_platform.modules.bots.repository import lock_claim

        await lock_claim(session, claim)
        await RunService.fenced(session, claim)
        actor = await self.execution_access.authorize(session, claim)
        actor.require(Permission.READ)
        actor.require(Permission.DATA_READ)
        if isinstance(call.arguments, HistoryReplayQuery):
            actor.require(Permission.EXECUTE)
        try:
            scope = await self._authorize_selection(session, call, claim, actor)
        except ToolFeedbackError as error:
            # 原回执复验失败不能被解释为尚未接受；不改变原子接受与防重事实。
            if await self._receipt(session, call, claim):
                raise DomainError(error.code, error.message, error.status_code) from error
            raise
        return actor, scope

    async def _revalidate(
        self, session: AsyncSession, call: HistoryToolCall, claim: RunClaim
    ) -> tuple[Actor, HistoryAccessScope]:
        """接受后或结果交付阶段只复核，不提供可重试输入拒绝。"""
        try:
            return await self._authorize(session, call, claim)
        except ToolFeedbackError as error:
            raise DomainError(error.code, error.message, error.status_code) from error

    async def _authorize_selection(
        self, session: AsyncSession, call: HistoryToolCall, claim: RunClaim, actor: Actor
    ) -> HistoryAccessScope:
        """可信身份已核验；输入选择与固定上下文分别来自call和claim。"""
        scope = await AgentHistoryAccess.scope(session, claim, call.config, actor, use_agent_context=self.execution_access.uses_agent_context)
        query = HistoryQueryService(session)
        query.require_selection(call.arguments, actor, scope)
        if isinstance(call.arguments, HistoryReplayQuery):
            raw = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
            if raw:
                context = AgentPolicyContext.model_validate(raw)
                if context.change_id and call.arguments.candidate_change_id not in {
                    None,
                    context.change_id,
                }:
                    raise InputRejectedError(
                        "POLICY_CONTEXT_MISMATCH", "不能切换会话绑定候选", 409,
                        correction="本次未接受新回放。仅使用本会话固定候选，或省略候选以回放原始版本；不要切换会话绑定。",
                    )
        if isinstance(call.arguments, HistoryTraceQuery):
            try:
                await query.sample(call.arguments, actor, scope)
            except DomainError as error:
                if error.code != "HISTORY_SAMPLE_NOT_FOUND":
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code,
                                         correction="请从授权历史目录核对样本及查询时间范围；本次没有接受回放，不要重发原业务请求。") from error
        if isinstance(call.arguments, ReportQuery):
            try:
                replays, _ = await ReportFactProjection(session).metadata(call.arguments, actor, scope)
            except DomainError as error:
                if error.code != "HISTORY_REPORT_NOT_FOUND":
                    raise
                raise InputRejectedError(error.code, error.message, error.status_code,
                                         correction="请从授权回放目录核对报告来源；不因报告查找失败重新执行业务或回放。") from error
            raw = (claim.inputs.get("policy_context") if self.execution_access.uses_agent_context else None)
            if raw:
                context = AgentPolicyContext.model_validate(raw)
                if context.change_id and any(
                    replay.candidate_change_id not in {None, context.change_id}
                    for replay in replays
                ):
                    raise InputRejectedError(
                        "POLICY_CONTEXT_MISMATCH", "报告不能混入其他会话候选", 409,
                        correction="本次未创建报告。只选择本会话固定候选或原始版本对应的回放事实，不自动修改绑定或重做回放。",
                    )
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.fenced(session, claim)
        return scope

    @staticmethod
    async def _receipt(
        session: AsyncSession, call: HistoryToolCall, claim: RunClaim
    ) -> AgentToolReceipt | None:
        receipt = await session.scalar(
            select(AgentToolReceipt).where(
                AgentToolReceipt.run_id == claim.internal_id,
                AgentToolReceipt.tool_call_id == call.tool_call_id,
            )
        )
        if receipt and receipt.input_digest != call.input_digest:
            raise DomainError("TOOL_IDEMPOTENCY_CONFLICT", "同一工具调用标识已绑定不同输入", 409)
        return receipt

    def _save(
        self, session: AsyncSession, call: HistoryToolCall, claim: RunClaim, result: JsonObject
    ) -> None:
        """与父运行行锁及短事务共用提交边界，返回体先检查资源上限。"""
        check_size(result, self.settings.payload_max_bytes)
        session.add(
            AgentToolReceipt(
                run_id=claim.internal_id,
                tool_call_id=call.tool_call_id,
                input_digest=call.input_digest,
                result=result,
            )
        )
