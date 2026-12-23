"""离线快照回放：历史结论只用于行为比较，绝不当作真实标签。"""

import asyncio
from dataclasses import replace
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, aware
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.changes.models import ChangeStatus
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.runs.business_identity import BusinessId, resolve_business_id
from agent_platform.modules.runs.models import Run, RunSnapshot, RunStatus
from agent_platform.modules.runs.replay_coverage import replay_coverage
from agent_platform.modules.runs.results import project_run_result
from agent_platform.modules.runs.schemas import (
    CompleteRunCommand,
    GenericRunCommand,
    RunClaim,
    RunOrigin,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner, RunnerOptions
from agent_platform.shared.contracts import DomainError, InputRejectedError
from agent_platform.shared.observability.contracts import MetricsRecorder


class ReplayCommand(BaseModel):
    """空候选复核原版；业务编号继承源，源缺失须显式提供且不改源输入。

    已知源编号与显式值不同返回 BUSINESS_ID_MISMATCH；修改候选后重复幂等键冲突。
    """

    source_run_id: str
    business_id: BusinessId | None = None
    candidate_change_id: str | None = None
    idempotency_key: str = Field(min_length=1, max_length=120)
    expected_candidate_revision: int | None = Field(default=None, ge=1)
    expected_candidate_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def exact_candidate(self) -> "ReplayCommand":
        """人工旧入口可省略约束；精确约束必须成对且只能用于候选。"""
        if (self.expected_candidate_revision is None) != (self.expected_candidate_digest is None):
            raise ValueError("候选修订与摘要必须同时提供")
        if self.expected_candidate_revision is not None and self.candidate_change_id is None:
            raise ValueError("精确约束需要候选标识")
        return self


class ReplaySnapshotStore:
    """复制原消费证据到回放运行，来源缺失时返回 None，Runner 明确报告缺失。"""

    def __init__(self, database: Database, claim: RunClaim, source_run_id: int) -> None:
        self.database = database
        self.claim = claim
        self.source_run_id = source_run_id
        self.destination = DbSnapshotStore(database, claim)

    async def get(self, key: str) -> dict[str, Any] | None:
        """先读本次已固定证据，再读取同租户源运行；从不调用数据连接器。"""
        existing = await self.destination.get(key)
        if existing is not None:
            return existing
        async with self.database.sessions() as session:
            snapshot = await session.scalar(
                select(RunSnapshot)
                .join(Run, Run.id == RunSnapshot.run_id)
                .where(
                    RunSnapshot.run_id == self.source_run_id,
                    Run.tenant_id == self.claim.context.tenant_id,
                    RunSnapshot.snapshot_key == key,
                )
            )
            value = snapshot.payload if snapshot else None
        if value is not None:
            await self.destination.put(key, value)
        return value

    async def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        """批量复制原节点支撑记录；父run锁保护固定副本，绝不创建模型步骤。"""
        from agent_platform.modules.runs.llm_journal import DbLlmJournal

        if len(keys) > DbLlmJournal.MAX_RECORDS:
            raise DomainError("LLM_EVIDENCE_LIMIT", "回放证据数量超过上限", 409)
        async with self.database.sessions.begin() as session:
            await RunService.assert_fenced(session, self.claim)
            rows = (await session.execute(select(RunSnapshot.snapshot_key, RunSnapshot.payload).where(
                RunSnapshot.run_id == self.claim.internal_id, RunSnapshot.snapshot_key.in_(keys)))).all()
            found = {key: payload for key, payload in rows}
            missing = set(keys) - found.keys()
            if missing:
                original = (await session.execute(select(RunSnapshot.snapshot_key, RunSnapshot.payload).join(Run, Run.id == RunSnapshot.run_id).where(
                    RunSnapshot.run_id == self.source_run_id, Run.tenant_id == self.claim.context.tenant_id,
                    RunSnapshot.snapshot_key.in_(missing)))).all()
                for key, payload in original:
                    session.add(RunSnapshot(run_id=self.claim.internal_id, snapshot_key=key, payload=payload, attempt=self.claim.attempt))
                    found[key] = payload
            return found

    async def put(self, key: str, value: dict[str, Any]) -> None:
        """回放禁止产生新采集数据，只有 get 的固定证据复制路径可写。"""
        raise DomainError("REPLAY_FETCH_FORBIDDEN", "回放禁止重新采集数据")


class ReplayService:
    """用相同 Compiler/Runner 执行离线比较，固定原输入、原 as_of 与来源授权维度。"""

    def __init__(
        self, database: Database, settings: Settings, *, metrics: MetricsRecorder | None = None
    ) -> None:
        self.database = database
        self.settings = settings
        self.metrics = metrics
        self.runs = RunService(database, settings, metrics=metrics)

    async def evaluate(self, command: ReplayCommand, actor: Actor) -> dict[str, Any]:
        """接受并执行有界单样本回放；失败返回明确覆盖报告，不退回实时取数。"""
        async with self.database.sessions() as session:
            prepared = await self._prepare(session, command, actor)
        # 人工入口没有父运行锁，沿用通用独立接受的唯一键竞争/幂等读取。
        # 已编译的固定命令不得因竞争重读最新候选而被替换。
        run = await self.runs.submit_generic(prepared, actor)
        return await self.execute(run.uid, actor)

    async def accept(
        self,
        session: AsyncSession,
        command: ReplayCommand,
        actor: Actor,
        *,
        agent: bool = False,
        origin: RunOrigin | None = None,
    ) -> Run:
        """在调用者短事务中固定来源/候选并接受子运行，不提交且不采集外部数据。

        Agent 网关可与父 fence 和 PENDING 回执原子提交。精确约束与候选读取
        共用同一快照，后续候选编辑不改变已接受的回放；旧人工接口仍取当前候选。
        """
        prepared = await self._prepare(session, command, actor, agent=agent)
        return await self.runs.accept_generic(session, prepared, actor, origin=origin)

    async def _prepare(
        self,
        session: AsyncSession,
        command: ReplayCommand,
        actor: Actor,
        *,
        agent: bool = False,
    ) -> GenericRunCommand:
        """读取并编译一次固定输入，供独立人工接受与Agent原子接受共用。

        只执行ORM读取和有界本地编译；调用方决定事务提交和幂等竞争处理。
        精确候选在同一读取结果上校验，不能在重试时重新选择最新版本。
        """
        actor.require(Permission.READ)
        actor.require(Permission.EXECUTE)
        actor.require(Permission.DATA_READ)
        source = await session.scalar(
            select(Run).where(
                Run.uid == parse_public_uid(command.source_run_id),
                RunService.visible_condition(actor),
            )
        )
        if source is None:
            raise DomainError("NOT_FOUND", "运行不存在", 404)
        if source.kind not in {"RULE", "SIMULATION"}:
            raise InputRejectedError("REPLAY_SOURCE_UNSUPPORTED", "只能回放规则或模拟运行",
                                     correction="本次未接受新回放。选择授权历史目录中的规则或模拟运行，不创建替代业务请求。")
        if source.status not in {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.TIMED_OUT}:
            raise InputRejectedError("REPLAY_SOURCE_NOT_TERMINAL", "源运行尚未完成或已取消", 409,
                                     correction="本次未接受新回放。等待源运行明确终结，或选择允许回放的历史样本；不要重复提交源运行。")
        bundle = source.bundle
        expected_digest = source.bundle_digest
        candidate_revision = None
        if command.candidate_change_id:
            candidate = await RuleService(session, self.settings, autocommit=False).get(
                command.candidate_change_id, actor
            )
            if candidate.policy_id != source.policy_id:
                raise InputRejectedError("REPLAY_POLICY_MISMATCH", "候选必须属于源运行策略",
                                         correction="本次未接受新回放。核对授权来源与同策略候选；保持会话绑定，不自动换策略。")
            if candidate.status == ChangeStatus.ARCHIVED:
                raise InputRejectedError("CHANGE_ARCHIVED", "已归档候选不能作为回放候选", 409,
                                         correction="本次未接受新回放。说明候选只读限制，需要其他候选时请用户选择对应草稿与会话。")
            if command.expected_candidate_revision is not None and (
                candidate.revision != command.expected_candidate_revision
                or candidate.content_digest != command.expected_candidate_digest
            ):
                raise DomainError("REVISION_CONFLICT", "回放候选修订或摘要已改变", 409)
            bundle = candidate.bundle
            expected_digest = candidate.content_digest
            candidate_revision = candidate.revision
        plan = await asyncio.to_thread(PolicyCompiler().compile_snapshot, bundle, expected_digest)
        return GenericRunCommand(
            kind="REPLAY",
            mode="AGENT_REPLAY"
            if agent or source.mode == "AGENT_SIMULATION"
            else "SNAPSHOT_REPLAY",
            request_id=command.idempotency_key,
            business_id=resolve_business_id(
                source_business_id=source.business_id,
                supplied_business_id=command.business_id,
            ),
            scenario="snapshot-replay",
            policy_id=await session.scalar(select(Policy.uid).where(Policy.id == source.policy_id)),
            candidate_change_id=command.candidate_change_id,
            candidate_revision=candidate_revision,
            policy_version=source.policy_version if not command.candidate_change_id else None,
            snapshot=plan.snapshot,
            payload={
                "source_run_id": source.uid,
                "candidate_change_id": command.candidate_change_id,
                "candidate_revision": candidate_revision,
                "source_inputs": source.inputs,
            },
            deadline_seconds=self.settings.run_lease_seconds,
        )

    async def execute(self, run_id: str, actor: Actor) -> dict[str, Any]:
        """只执行已接受的固定子运行；恢复不重查候选，也不重新接受最新版本。

        取消等待完成后显式取消子运行，防止遗留 RUNNING 被作为工具成功。
        活跃或失败子运行只返回其真实状态，调用方不能把它当成完成回执。
        """
        actor.require(Permission.EXECUTE)
        actor.require(Permission.DATA_READ)
        run = await self.runs.get(run_id, actor)
        if run.kind != "REPLAY":
            raise DomainError("NOT_FOUND", "回放不存在", 404)
        source = await self.runs.get(str(run.inputs["source_run_id"]), actor)
        plan = await asyncio.to_thread(
            PolicyCompiler().compile_snapshot, run.bundle, run.bundle_digest
        )
        claim = await self.runs.claim(run.uid, kind="REPLAY")
        if claim is None:
            return await self.report(run.uid, actor)
        async with self.database.sessions() as session:
            source_actor_uid = await session.scalar(
                select(Identity.uid).where(Identity.id == source.actor_id)
            )
        if source_actor_uid is None:
            raise DomainError("IDENTITY_NOT_FOUND", "来源身份不存在", 404)
        context = replace(
            claim.context,
            actor_id=source_actor_uid,
            permissions=frozenset(source.permissions),
            as_of_time=aware(source.as_of_time),
        )
        runner = PolicyRunner(options=RunnerOptions(replay=True), metrics=self.metrics)
        try:
            outcome = await runner.evaluate(
                plan, source.inputs, context, ReplaySnapshotStore(self.database, claim, source.id)
            )
            await self.runs.complete(
                claim,
                CompleteRunCommand(
                    result=outcome.result, trace=outcome.trace, bundle_digest=outcome.bundle_digest
                ),
            )
        except asyncio.CancelledError:
            await self.runs.cancel(run.uid, actor)
            raise
        except DomainError as error:
            try:
                await self.runs.fail(claim, error)
            except DomainError as stale:
                if stale.code != "STALE_ATTEMPT":
                    raise
                await self.runs.expire_owned(claim, error)
        return await self.report(run.uid, actor)

    async def report(self, run_id: str, actor: Actor) -> dict[str, Any]:
        """行为差异和数据覆盖与标签准确率分离；无标签时不计算准确率。"""
        actor.require(Permission.DATA_READ)
        run = await self.runs.get(run_id, actor)
        if run.kind != "REPLAY":
            raise DomainError("NOT_FOUND", "回放不存在", 404)
        source = await self.runs.get(str(run.inputs["source_run_id"]), actor)
        trace = run.trace or []
        coverage = replay_coverage(run.bundle, trace)
        effective = project_run_result(run.result, run.fallback_result)
        source_effective = project_run_result(source.result, source.fallback_result)
        return {
            "id": run.uid,
            "run_id": run.uid,
            "source_run_id": source.uid,
            "status": run.status,
            "candidate_change_id": run.inputs.get("candidate_change_id"),
            "candidate_revision": run.candidate_revision,
            "bundle_digest": run.bundle_digest,
            "result": run.result,
            "source_result": source.result,
            "fallback_result": run.fallback_result,
            "effective_result": effective.effective_result,
            "result_source": effective.result_source,
            "source_effective_result": source_effective.effective_result,
            "source_result_source": source_effective.result_source,
            "effective_result_changed": (
                effective.effective_result != source_effective.effective_result
                or effective.result_source != source_effective.result_source
            )
            if run.completed_at is not None and source.completed_at is not None
            else None,
            "error": run.error,
            "trace": trace,
            "behavior_changed": (run.result != source.result)
            if run.status == RunStatus.SUCCEEDED
            and source.status == RunStatus.SUCCEEDED
            and source.result is not None
            else None,
            "coverage": coverage.to_json(),
            "labels": {
                "status": "NOT_AVAILABLE",
                "accuracy": None,
                "message": "历史决策不是已核实标签，不计算准确率",
            },
        }
