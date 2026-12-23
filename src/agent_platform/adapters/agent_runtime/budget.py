"""持久 Agent 预算：先预留后调用，恢复不会重新获得已消耗额度。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database, aware, database_now
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.agents.usage_contracts import ReportedModelUsage
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage, ModelRequestOutcome
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunAttempt
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError


@dataclass(frozen=True, kw_only=True)
class ModelReservation:
    """请求发出前的 token 上界；崩溃或供应商不报 usage 时不退还。"""

    tokens: int
    call_index: int = 0


class AgentBudget:
    """所有计数在统一 run 行锁下修改，不跨外部调用持有事务。"""

    def __init__(self, database: Database, claim: RunClaim, config: AgentConfig) -> None:
        self.database, self.claim, self.config = database, claim, config

    async def _reserved_usage(
        self, session: AsyncSession, call_index: int
    ) -> AgentModelRequestUsage | None:
        """持有父 run 行锁时，以运行和调用序号的唯一组合读取原预留事实。"""
        return await session.scalar(
            select(AgentModelRequestUsage).where(
                AgentModelRequestUsage.run_id == self.claim.internal_id,
                AgentModelRequestUsage.call_index == call_index,
            )
        )

    async def start(self) -> datetime | None:
        """显式null不设活动时限；有期限时扣除历史耗时并服从父运行期限。"""
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            row = await session.get(AgentRun, self.claim.internal_id)
            if row is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent 运行扩展不存在", 409)
            limit = self.config.execution.timeout_seconds
            remaining = None if limit is None else limit - row.execution_seconds
            if remaining is not None and remaining <= 0:
                raise DomainError("AGENT_TIME_BUDGET", "Agent 活动时间预算耗尽", 409)
            now = await database_now(session)
            deadlines = []
            if remaining is not None:
                deadlines.append(now + timedelta(seconds=remaining))
            if self.claim.context.deadline is not None:
                deadlines.append(self.claim.context.deadline.replace(tzinfo=None))
            row.budget_deadline = min(deadlines) if deadlines else None
            return aware(row.budget_deadline) if row.budget_deadline is not None else None

    def _time_exhausted(self, row: AgentRun, now: datetime) -> bool:
        """只有固定配置和父运行均明确无限时，空活动期限才不是初始化缺失。"""
        if row.budget_deadline is None:
            return self.config.execution.timeout_seconds is not None or self.claim.context.deadline is not None
        return row.budget_deadline <= now

    async def reserve_model(self, input_tokens_bound: int, *, output_tokens_bound: int | None = None) -> ModelReservation:
        """按最终载荷上界预留；行锁内用数据库时间验证持久活动期限。

        有限配置的活动期限缺失或到期时拒绝且不增加计数；明确无限仍校验其余额度。
        UTF-8 字节上界包含消息和工具 schema；禁止隐式 SDK 重试绕过次数。
        """
        # 输入窗口由受管压缩层按token估算及物理窗口检查；此处字节上界只用于计费预留。
        # 摘要使用更小的输出额度，但与普通请求共享同一持久账本。
        output_bound = self.config.model.max_tokens if output_tokens_bound is None else output_tokens_bound
        if not 1 <= output_bound <= self.config.model.max_tokens:
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "模型输出预留额度无效", 409)
        tokens = input_tokens_bound + output_bound
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            row = await session.get(AgentRun, self.claim.internal_id)
            if row is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent 运行扩展不存在", 409)
            if self._time_exhausted(row, await database_now(session)):
                raise DomainError("AGENT_TIME_BUDGET", "Agent 活动时间预算耗尽", 409)
            if row.model_calls >= self.config.execution.max_model_calls:
                raise DomainError("AGENT_MODEL_BUDGET", "模型调用次数耗尽", 409)
            if row.tokens_reserved + tokens > self.config.execution.max_tokens:
                raise DomainError("AGENT_TOKEN_BUDGET", "模型 token 预算不足", 409)
            row.model_calls += 1
            row.tokens_reserved += tokens
            reservation = ModelReservation(tokens=tokens, call_index=row.model_calls)
            session.add(
                AgentModelRequestUsage(
                    run_id=self.claim.internal_id,
                    call_index=reservation.call_index,
                    reserved_tokens=tokens,
                    started_at=await database_now(session),
                    settled=False,
                    outcome=ModelRequestOutcome.RESERVED,
                )
            )
        return reservation

    async def check_model_capacity(self, *, output_tokens_bound: int | None = None) -> None:
        """退避前检查本类请求的最低输出额度；真正发送前仍以完整输入重新预留。"""
        output_bound = self.config.model.max_tokens if output_tokens_bound is None else output_tokens_bound
        if not 1 <= output_bound <= self.config.model.max_tokens:
            raise DomainError("AGENT_CONFIG_INCOMPLETE", "模型输出预留额度无效", 409)
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            row = await session.get(AgentRun, self.claim.internal_id)
            if row is not None and self._time_exhausted(row, await database_now(session)):
                raise DomainError("AGENT_TIME_BUDGET", "Agent 活动时间预算耗尽", 409)
            if row is None or row.model_calls >= self.config.execution.max_model_calls:
                raise DomainError("AGENT_MODEL_BUDGET", "模型调用次数耗尽", 409)
            if (
                row.tokens_reserved + output_bound
                > self.config.execution.max_tokens
            ):
                raise DomainError("AGENT_TOKEN_BUDGET", "模型 token 预算不足", 409)

    async def settle_model(
        self,
        reservation: ModelReservation,
        actual_tokens: int | None,
        *,
        reported: ReportedModelUsage | None = None,
    ) -> None:
        """预算和已报告用量同事务结算；重复相同结算无副作用，冲突不二次退款。

        账本记录受管理的物理模型请求；测试注入模型同样必须有预留事实。成功但没有
        usage 的请求标记SUCCEEDED而settled=false，预算保留，未知不变成0。
        """
        if reported is not None and reported.total_tokens != actual_tokens:
            raise DomainError("AGENT_USAGE_CONFLICT", "用量总数与结算值不一致", 409)
        if (
            actual_tokens is not None
            and (isinstance(actual_tokens, bool) or actual_tokens < 0)
        ):
            raise DomainError("AGENT_USAGE_INVALID", "模型报告用量无效", 409)
        exceeded = False
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            row = await session.get(AgentRun, self.claim.internal_id)
            if row is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent 运行扩展不存在", 409)
            usage = await self._reserved_usage(session, reservation.call_index)
            if usage is None or usage.reserved_tokens != reservation.tokens:
                raise DomainError("AGENT_USAGE_MISSING", "模型预留账本不存在或不匹配", 409)
            if usage.finished_at is not None:
                if (
                    usage.outcome != ModelRequestOutcome.SUCCEEDED
                    or usage.reported_total_tokens != actual_tokens
                    or (
                        reported is not None
                        and (usage.reported_input_tokens, usage.reported_output_tokens)
                        != (reported.input_tokens, reported.output_tokens)
                    )
                ):
                    raise DomainError(
                        "AGENT_USAGE_CONFLICT", "同一模型尝试已有不同结算事实", 409
                    )
                exceeded = row.tokens_reserved > self.config.execution.max_tokens
            else:
                usage.finished_at = await database_now(session)
                usage.outcome = ModelRequestOutcome.SUCCEEDED
                usage.settled = actual_tokens is not None
                usage.reported_total_tokens = actual_tokens
                usage.reported_input_tokens = reported.input_tokens if reported else None
                usage.reported_output_tokens = reported.output_tokens if reported else None
                if actual_tokens is not None:
                    row.tokens_reserved += actual_tokens - reservation.tokens
                exceeded = row.tokens_reserved > self.config.execution.max_tokens
        if exceeded:
            raise DomainError("AGENT_TOKEN_BUDGET", "供应商报告的 token 用量超过运行预算", 409)

    async def finish_model(
        self, reservation: ModelReservation, outcome: ModelRequestOutcome
    ) -> None:
        """记录失败/取消的可证明观察，不退预算；允许终态但绝不写另一attempt。

        不使用正常执行fence，因取消已经改变Run状态；仍锁定tenant/run并核对
        attempt/token。未知死亡没有回调，账本保留RESERVED，不推断已发送。
        """
        if outcome not in {
            ModelRequestOutcome.FAILED,
            ModelRequestOutcome.CANCELLED,
            ModelRequestOutcome.TIMED_OUT,
            ModelRequestOutcome.UNKNOWN,
        }:
            raise ValueError("finish_model只记录未成功的观察结果")
        async with self.database.sessions.begin() as session:
            run = await session.scalar(
                select(Run)
                .where(Run.id == self.claim.internal_id, Run.tenant_id == self.claim.context.tenant_id)
                .with_for_update()
            )
            if run is None or run.attempt != self.claim.attempt:
                return
            attempt = await session.scalar(
                select(RunAttempt).where(
                    RunAttempt.run_id == run.id, RunAttempt.attempt == self.claim.attempt
                )
            )
            if attempt is None or attempt.token != self.claim.context.attempt_token:
                return
            # cancel/timeout会清空Run活动token，但同attempt的持久token仍能证明观察者归属。
            if (
                run.status not in TERMINAL_STATUSES
                and run.attempt_token != self.claim.context.attempt_token
            ):
                return
            usage = await self._reserved_usage(session, reservation.call_index)
            if usage is not None and usage.finished_at is None:
                usage.outcome = outcome
                usage.finished_at = await database_now(session)

    async def reserve_tool(self) -> None:
        """所有工具（含沙盒文件操作）统一计数，重放也不能重置额度。"""
        async with self.database.sessions.begin() as session:
            await RunService.lock_attempt(session, self.claim)
            row = await session.get(AgentRun, self.claim.internal_id)
            if row is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent 运行扩展不存在", 409)
            if row.tool_calls >= self.config.execution.max_tool_calls:
                raise DomainError("AGENT_TOOL_BUDGET", "工具调用次数耗尽", 409)
            row.tool_calls += 1

    async def finish(self, elapsed_seconds: float) -> None:
        """图关闭后记录实际耗时；允许终态清理，但绝不更新另一 attempt。"""
        async with self.database.sessions.begin() as session:
            run = await session.scalar(
                select(Run)
                .where(Run.id == self.claim.internal_id, Run.tenant_id == self.claim.context.tenant_id)
                .with_for_update()
            )
            if run is None or run.attempt != self.claim.attempt:
                return
            row = await session.get(AgentRun, self.claim.internal_id)
            if row:
                # MySQL stores this counter at microsecond precision. Round
                # before assignment so strict SQL mode does not reject the
                # binary float's extra fractional digits as truncation.
                row.execution_seconds += round(max(0, elapsed_seconds), 6)

    @staticmethod
    def remaining(deadline: datetime | None) -> float | None:
        """None取消本地计时，权威写入仍受数据库租约及fencing保护。"""
        return max(0, (deadline - datetime.now(UTC)).total_seconds()) if deadline is not None else None
