"""Workflow 节点执行适配：复用工具网关和真实 Agent Worker，固定输入及执行证据。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from sqlalchemy import select
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.compiler import validate_value
from agent_platform.modules.policies.llm.access import PolicyNodeAccess, current_workflow_actor
from agent_platform.modules.policies.llm.runtime_contracts import LlmNodeRequest, LlmNodeResult
from agent_platform.modules.policies.llm.validation import render_template
from agent_platform.modules.runs.llm_journal import DbLlmJournal
from agent_platform.modules.runs.models import Run, RunSnapshot, RunStatus
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError, ExecutionContext, SnapshotStore
from agent_platform.shared.json import digest
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, JsonObject

if TYPE_CHECKING:
    from agent_platform.bootstrap.runtime import Runtime


class _ChildPolling:
    """一次子运行独占等待状态。父期限为空时，连续待审批也有明确的单调时钟上限。"""

    POLL_SECONDS: Final = 1
    APPROVAL_POLL_MAX_SECONDS: Final = 15

    def __init__(self, *, deadline: datetime | None, approval_wait_seconds: int) -> None:
        self.deadline = deadline
        self.approval_wait_seconds = approval_wait_seconds
        self._approval_until: float | None = None
        self._delay = self.POLL_SECONDS

    async def wait(self, status: str) -> None:
        """不捕获取消，不改变子运行审批状态。普通状态清除上一轮等待时间。"""
        if status == RunStatus.WAITING_APPROVAL:
            self._delay = min(self._delay * 2, self.APPROVAL_POLL_MAX_SECONDS)
            if self.deadline is None and self._approval_until is None:
                self._approval_until = asyncio.get_running_loop().time() + self.approval_wait_seconds
        else:
            self._delay = self.POLL_SECONDS
            self._approval_until = None
        if self.deadline is not None:
            remaining = (self.deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                raise DomainError("DEADLINE_EXCEEDED", "Workflow 等待子运行超时", 504)
            await asyncio.sleep(min(remaining, self._delay))
        elif self._approval_until is not None:
            remaining = self._approval_until - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise DomainError("WORKFLOW_APPROVAL_TIMEOUT", "Workflow 等待子运行审批超时", 504)
            await asyncio.sleep(min(remaining, self._delay))
        else:
            await asyncio.sleep(self._delay)


class WorkflowExecution:
    """节点结束前保留父运行心跳；子 Agent 由原单写入者协议领取和恢复。"""

    def _polling(self, claim: RunClaim) -> _ChildPolling:
        return _ChildPolling(
            deadline=claim.context.deadline,
            approval_wait_seconds=self.runtime.settings.workflow_approval_wait_seconds,
        )

    SIMULATION_MODES = frozenset(
        {"SIMULATION", "SNAPSHOT_REPLAY", "AGENT_SIMULATION", "AGENT_REPLAY", "REPLAY"}
    )

    @classmethod
    def _child_policy_mode(cls, claim: RunClaim) -> str:
        """模拟/回放父流程的策略子运行继承同一模式，避免进入正式投递链路。"""
        return claim.mode if claim.mode in cls.SIMULATION_MODES else "WORKFLOW"

    @classmethod
    def _child_agent_mode(cls, claim: RunClaim) -> str:
        """模拟/回放父流程的 Agent 子运行继承同一冻结模式。"""
        return claim.mode if claim.mode in cls.SIMULATION_MODES else "WORKFLOW"

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    @staticmethod
    def _resolve_parent(source_parent: str | None, marker_parent: str | None) -> str | None:
        """Resolve normalized and legacy parent IDs without allowing divergence."""
        if source_parent is not None and marker_parent is not None and source_parent != marker_parent:
            raise DomainError("WORKFLOW_PARENT_CONFLICT", "规范化父关系与兼容标记不一致", 409)
        return source_parent or marker_parent

    @staticmethod
    async def replay(request: LlmNodeRequest, snapshots: SnapshotStore) -> LlmNodeResult:
        """从原运行精确读取，不初始化数据库、模型或工具客户端。"""
        identity = digest({"node": request.node.model_dump(mode="json"), "inputs": request.inputs})
        key = f"workflow:{request.node.id}:{identity}:final"
        fixed = await snapshots.get(key)
        if not isinstance(fixed, dict) or fixed.get("identity") != identity:
            raise DomainError("SNAPSHOT_MISSING", "Workflow 节点缺少匹配证据，禁止回放补发", 409)
        value = JSON_OBJECT_ADAPTER.validate_python(fixed.get("value"))
        validate_value(value, request.node.config.output_schema)
        return LlmNodeResult(value=value, evidence={"reused": True}, evidence_key=key)

    async def evaluate(
        self,
        request: LlmNodeRequest,
        context: ExecutionContext,
        snapshots: SnapshotStore,
        *,
        replay: bool,
    ) -> LlmNodeResult:
        """回放只消费精确证据；没有完成事实时不重新发送外部工具请求。"""
        identity = digest({"node": request.node.model_dump(mode="json"), "inputs": request.inputs})
        key = f"workflow:{request.node.id}:{identity}:final"
        fixed = await snapshots.get(key)
        if fixed is not None and replay:
            stored = JSON_OBJECT_ADAPTER.validate_python(fixed)
            if stored.get("identity") != identity or not isinstance(stored.get("value"), dict):
                raise DomainError("WORKFLOW_EVIDENCE_MISMATCH", "节点证据与固定输入不一致", 409)
            value = JSON_OBJECT_ADAPTER.validate_python(stored["value"])
            validate_value(value, request.node.config.output_schema)
            return LlmNodeResult(value=value, evidence={"reused": True}, evidence_key=key)
        if replay:
            raise DomainError("SNAPSHOT_MISSING", "Workflow 节点缺少原执行证据，禁止回放补发", 409)
        db, settings = self.runtime.database, self.runtime.settings
        async with db.sessions.begin() as session:
            row = await session.scalar(
                select(Run).where(
                    Run.uid == parse_public_uid(context.run_id), Run.tenant_id == context.tenant_id
                )
            )
            if row is None or row.bundle_digest != request.plan.bundle_digest:
                raise DomainError("WORKFLOW_CONTEXT_MISMATCH", "节点与已接受运行不一致", 409)
            claim = RunClaim(
                run_id=row.uid,
                internal_id=row.id,
                attempt=row.attempt,
                context=context,
                bundle=row.bundle,
                inputs=row.inputs,
                bundle_digest=row.bundle_digest,
                mode=row.mode,
            )
            await RunService.fenced(session, claim)
            if request.node.kind == "knowledge":
                from agent_platform.modules.workflows.knowledge import retrieve_knowledge

                actor = await current_workflow_actor(db, session, claim, read_knowledge=True)
                value = await retrieve_knowledge(session, request, actor)
                if fixed is not None:
                    previous = fixed.get("value")
                    if isinstance(previous, dict) and previous.get("matched") is True and value != previous:
                        raise DomainError(
                            "KNOWLEDGE_CITATION_REVOKED", "原命中条目已撤回，停止本次执行", 403
                        )
        if request.node.kind == "knowledge":
            if fixed is not None:
                return await self.replay(request, snapshots)
            return await self._store_result(request, snapshots, identity, key, value)
        access = PolicyNodeAccess(db, settings, claim, request.node.id)
        await access.check()
        if fixed is not None:
            return await self.replay(request, snapshots)
        journal = DbLlmJournal(db, claim, access, f"workflow:{request.node.id}:{identity}:")
        access.journal_prefix = journal.prefix
        deadline = datetime.fromisoformat(await journal.start())
        access.node_deadline = deadline
        remaining = (deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise DomainError("DEADLINE_EXCEEDED", "Workflow 节点时限已耗尽", 408)
        try:
            async with asyncio.timeout(remaining):
                actor = await access.check()
                if request.node.kind == "tool":
                    from agent_platform.modules.agents.tools.builtin_dispatcher import (
                        BuiltinToolDispatcher,
                    )

                    config = request.node.config.tool
                    if config is None:
                        raise DomainError("WORKFLOW_CONFIG_MISSING", "工具配置缺失", 409)
                    pending = await journal.reserve(
                        "tool", 0, {"name": config.name, "arguments": request.inputs}
                    )
                    if pending.completed is not None:
                        value = JSON_OBJECT_ADAPTER.validate_python(pending.completed["value"])
                    else:
                        dispatcher = BuiltinToolDispatcher(
                            db,
                            settings,
                            self.runtime,
                            claim,
                            config=access.fixed(claim),
                            access=access,
                        )
                        value = JSON_OBJECT_ADAPTER.validate_python(
                            await dispatcher.execute(
                                config.name,
                                request.inputs,
                                digest({"run": context.run_id, "node": request.node.id}),
                            )
                        )
                        await journal.complete(pending, {"value": value, "status": "completed"})
                elif request.node.kind == "policy":
                    value = await self._policy(request, claim, actor)
                else:
                    value = await self._agent(request, claim, actor)
                await access.check()
                return await self._store_result(request, snapshots, identity, key, value)
        except TimeoutError as error:
            raise DomainError(
                "DEADLINE_EXCEEDED", "Workflow 节点超时；已发送动作不可视为回滚", 408
            ) from error

    @staticmethod
    async def _store_result(
        request: LlmNodeRequest, snapshots: SnapshotStore, identity: str, key: str, value: JsonObject
    ) -> LlmNodeResult:
        """成功值先校验并固定，再交给下游；保留同次执行的引用与原文。"""
        validate_value(value, request.node.config.output_schema)
        await snapshots.put(key, {"identity": identity, "value": value})
        saved = await snapshots.get(key)
        if saved is None:
            raise DomainError("SNAPSHOT_NOT_PERSISTED", "Workflow 节点结果未持久化", 409)
        return LlmNodeResult(
            value=JSON_OBJECT_ADAPTER.validate_python(saved["value"]),
            evidence={"node_kind": request.node.kind, "reused": False},
            evidence_key=key,
        )

    async def _agent(self, request: LlmNodeRequest, claim: RunClaim, actor: Actor) -> JsonObject:
        """幂等创建独立会话；内联调用原 Worker 避免父流程占满队列造成子任务饥饿。"""
        from agent_platform.modules.agents.conversations import (
            ConversationService,
            WorkflowParentBinding,
        )
        from agent_platform.modules.agents.schemas import CreateThreadCommand, SendMessageCommand
        from agent_platform.modules.agents.worker import AgentWorker

        config = request.node.config.agent
        if config is None:
            raise DomainError("WORKFLOW_CONFIG_MISSING", "Agent 配置缺失", 409)
        await self._require_depth(claim)
        service = ConversationService(self.runtime.database, self.runtime.settings)
        request_key = digest({"run": claim.run_id, "node": request.node.id})
        thread = await service.create(
            CreateThreadCommand(
                profile_id=config.profile_id,
                published_revision=config.revision,
                title=f"Workflow · {request.node.id}",
                idempotency_key=request_key,
            ),
            actor,
        )
        from agent_platform.modules.agents.config_loader import AgentConfigLoader
        from agent_platform.modules.agents.profiles import AgentProfileService

        async with self.runtime.database.sessions() as session:
            profiles = AgentProfileService(session, self.runtime.settings)
            profile = await profiles.get(config.profile_id, actor)
            snapshot = await profiles.snapshot(profile, config.revision, actor)
            input_mode = AgentConfigLoader.load(snapshot["config"]).config.prompt.input_mode
        result = await service.send(
            str(thread["id"]),
            SendMessageCommand(
                content=render_template(config.task_template, request.inputs),
                structured_input=request.inputs if input_mode == "json" else None,
                idempotency_key=request_key,
            ),
            actor,
            workflow_parent=WorkflowParentBinding(
                claim=claim,
                node_id=request.node.id,
                mode=self._child_agent_mode(claim),
            ),
        )
        run_id = str(result["id"])
        persistence = await self.runtime.workflow_agent_persistence()
        worker = AgentWorker(
            self.runtime.database, self.runtime.settings, self.runtime, persistence
        )
        await worker.execute(run_id)
        polling = self._polling(claim)
        while True:
            execute_resumed = False
            async with self.runtime.database.sessions() as session:
                child = await session.scalar(
                    select(Run).options(load_only(Run.status, Run.result, Run.next_attempt_at)).where(
                        Run.uid == parse_public_uid(run_id), Run.tenant_id == actor.tenant_id
                    )
                )
                if child is None:
                    raise DomainError("WORKFLOW_CHILD_MISSING", "Agent 子运行不可用", 404)
                if child.status == "SUCCEEDED":
                    return {"result": child.result, "run_id": run_id, "thread_id": thread["id"]}
                execute_resumed = child.status in {"QUEUED", "RETRY_WAIT"}
                if child.status in {"FAILED", "CANCELLED", "TIMED_OUT"}:
                    raise DomainError("WORKFLOW_AGENT_FAILED", f"Agent 子运行未成功：{run_id}", 409)
            if execute_resumed:
                # 确认后的恢复仍由原 Worker 争用单写入者，避免父流程占满队列。
                await worker.execute(run_id)
            await polling.wait(child.status)

    async def _require_depth(self, claim: RunClaim, target_policy_id: str | None = None) -> None:
        """沿规范化父关系限制递归，旧标记只能兼容且不得与其冲突。

        ``Run.source_run_id`` 是当前接受协议写入的权威关系。早期运行可能
        只有 ``workflow:parent`` 快照，因此在缺少规范化关系时才读取该标记。
        两者同时存在却指向不同父运行时必须拒绝，避免攻击者用旧标记把调用
        链切换到较浅的伪造分支来绕过循环和深度限制。
        """
        from agent_platform.modules.policies.models import Policy
        from agent_platform.modules.workflows.contracts import WorkflowLimits

        current = claim.run_id
        seen: set[str] = set()
        async with self.runtime.database.sessions() as session:
            # MAX_DEPTH 表示父调用边数。父关系优先使用规范化 source_run_id，
            # 旧运行才回退到自身主键下的 workflow:parent 快照，绝不扫描回执 JSON。
            depth = 0
            while True:
                if current in seen:
                    raise DomainError("WORKFLOW_CALL_CYCLE", "Workflow 子调用存在循环", 409)
                seen.add(current)
                row = await session.scalar(
                    select(Run).where(
                        Run.uid == parse_public_uid(current),
                        Run.tenant_id == claim.context.tenant_id,
                    )
                )
                if row is None:
                    raise DomainError("WORKFLOW_PARENT_MISSING", "父运行不可用", 409)
                if target_policy_id is not None and row.policy_id is not None:
                    policy_uid = await session.scalar(
                        select(Policy.uid).where(
                            Policy.id == row.policy_id,
                            Policy.tenant_id == claim.context.tenant_id,
                        )
                    )
                    if policy_uid == target_policy_id:
                        raise DomainError(
                            "WORKFLOW_CALL_CYCLE", "不能在调用链中再次执行相同策略", 409
                        )
                marker = await session.scalar(
                    select(RunSnapshot).where(
                        RunSnapshot.run_id == row.id, RunSnapshot.snapshot_key == "workflow:parent"
                    )
                )
                marker_parent: str | None = None
                if marker is not None:
                    parent_id = marker.payload.get("run_id")
                    marker_parent = parse_public_uid(parent_id) if isinstance(parent_id, str) else None
                    if marker_parent is None:
                        raise DomainError("WORKFLOW_PARENT_INVALID", "父运行证据无效", 409)
                source_parent: str | None = None
                if row.source_run_id is not None:
                    source_parent = await session.scalar(
                        select(Run.uid).where(
                            Run.id == row.source_run_id,
                            Run.tenant_id == claim.context.tenant_id,
                        )
                    )
                    if source_parent is None:
                        raise DomainError("WORKFLOW_PARENT_MISSING", "父运行不可用", 409)
                    source_parent = parse_public_uid(source_parent)
                    if source_parent is None:
                        raise DomainError("WORKFLOW_PARENT_INVALID", "父运行身份无效", 409)
                # 规范化关系优先。只有历史行没有 source_run_id 时才接受旧标记。
                parent = self._resolve_parent(source_parent, marker_parent)
                if parent is None:
                    return
                depth += 1
                if depth > WorkflowLimits.MAX_DEPTH:
                    raise DomainError("WORKFLOW_DEPTH_EXCEEDED", "Workflow 子调用超过最大深度", 409)
                current = parent

    async def _policy(self, request: LlmNodeRequest, claim: RunClaim, actor: Actor) -> JsonObject:
        """同事务固定已发布策略、父关系及子运行；执行复用原 Worker 与故障恢复。"""
        from agent_platform.entrypoints.worker.execution import WorkerExecutor
        from agent_platform.modules.changes.rollout import PolicyTrafficService
        from agent_platform.modules.changes.service import RuleService
        from agent_platform.modules.policies.models import PolicyVersion
        from agent_platform.modules.runs.schemas import GenericRunCommand, RunOrigin, RunSourceKind

        config = request.node.config.policy
        if config is None:
            raise DomainError("WORKFLOW_CONFIG_MISSING", "策略引用缺失", 409)
        await self._require_depth(claim, config.policy_id)
        async with self.runtime.database.sessions.begin() as session:
            await RunService.fenced(session, claim)
            policy = await RuleService(
                session, self.runtime.settings, autocommit=False
            ).require_policy(config.policy_id, actor, lock=False)
            version = await session.scalar(
                select(PolicyVersion).where(
                    PolicyVersion.policy_id == policy.id,
                    PolicyVersion.tenant_id == actor.tenant_id,
                    PolicyVersion.version == config.version,
                )
            )
            if version is None:
                raise DomainError("VERSION_NOT_PUBLISHED", "策略引用版本未发布", 409)
            await PolicyTrafficService(session).require_full_release(policy, config.version)
            business_id = request.inputs.get("business_id", claim.inputs.get("business_id"))
            if not isinstance(business_id, str):
                raise DomainError("BUSINESS_ID_REQUIRED", "策略节点输入必须包含 business_id", 422)
            child_key = digest({"run": claim.run_id, "node": request.node.id})
            child = await RunService(self.runtime.database, self.runtime.settings).accept_generic(
                session,
                GenericRunCommand(
                    kind="RULE",
                    mode=self._child_policy_mode(claim),
                    request_id=child_key,
                    business_id=business_id,
                    scenario=policy.scenario,
                    payload={
                        **request.inputs,
                        "business_id": business_id,
                        "request_id": child_key,
                        "scenario": policy.scenario,
                    },
                    snapshot=version.bundle,
                    policy_id=policy.uid,
                    policy_version=config.version,
                    deadline_seconds=config.timeout_seconds,
                ),
                actor,
                origin=RunOrigin(kind=RunSourceKind.UNKNOWN, run_id=claim.run_id),
            )
            marker = await session.scalar(
                select(RunSnapshot).where(
                    RunSnapshot.run_id == child.id, RunSnapshot.snapshot_key == "workflow:parent"
                )
            )
            if marker is None:
                session.add(
                    RunSnapshot(
                        run_id=child.id,
                        snapshot_key="workflow:parent",
                        attempt=0,
                        payload={"run_id": claim.run_id, "node_id": request.node.id},
                    )
                )
            run_id = child.uid
            if claim.context.deadline is not None:
                from agent_platform.bootstrap.database import aware

                child.deadline = (
                    min(aware(child.deadline), claim.context.deadline)
                    if child.deadline
                    else claim.context.deadline
                )
            await ApplicationExecutionGuard.propagate_to_workflow_child(
                session, claim.internal_id, child
            )
        await WorkerExecutor(self.runtime.database, self.runtime.settings, self.runtime).execute(
            run_id, "RULE"
        )
        child_worker = WorkerExecutor(self.runtime.database, self.runtime.settings, self.runtime)
        polling = self._polling(claim)
        while True:
            resume = False
            async with self.runtime.database.sessions() as session:
                result = await session.scalar(
                    select(Run).options(load_only(Run.status, Run.result, Run.next_attempt_at)).where(
                        Run.uid == parse_public_uid(run_id), Run.tenant_id == actor.tenant_id
                    )
                )
                if result is None:
                    raise DomainError("WORKFLOW_CHILD_MISSING", "策略子运行不可用", 404)
                if result.status == "SUCCEEDED":
                    return {"result": result.result, "run_id": run_id}
                if result.status in {"FAILED", "CANCELLED", "TIMED_OUT"}:
                    raise DomainError("WORKFLOW_POLICY_FAILED", f"策略子运行未成功：{run_id}", 409)
                if result.status in {"QUEUED", "RETRY_WAIT"}:
                    from agent_platform.bootstrap.database import aware

                    resume = result.next_attempt_at is None or aware(result.next_attempt_at) <= datetime.now(UTC)
            if resume:
                await child_worker.execute(run_id, "RULE")
            await polling.wait(result.status)
