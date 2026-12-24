"""会话接受、消息投影和持久事件；thread 行锁决定唯一写入者。"""
from __future__ import annotations

from builtins import list as list_type
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.approval_binding import pending_approval
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.message_contracts import (
    AgentMessagePage,
    AgentMessagePageQuery,
    AgentMessageView,
)
from agent_platform.modules.agents.models import (
    AgentEvent,
    AgentMessage,
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
)
from agent_platform.modules.agents.policy_access import AgentPolicyAccess
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.prompt_contract import PromptContractService, PromptInput
from agent_platform.modules.agents.purge import PurgeState
from agent_platform.modules.agents.reply_history import reply_previews
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    AgentConfig,
    AgentPolicyContext,
    CreateThreadCommand,
    ResumeAgentCommand,
    ScheduledAgentInput,
    SendMessageCommand,
    ThreadListQuery,
)
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.models import Policy
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunSnapshot, RunStatus
from agent_platform.modules.runs.schemas import (
    GenericRunCommand,
    RunClaim,
    RunOrigin,
    RunSourceKind,
)
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import check_size, digest
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JSON_OBJECT_ADAPTER, STRING_LIST_ADAPTER


@dataclass(frozen=True, kw_only=True)
class WorkflowParentBinding:
    """Workflow 内部子 Agent 的可信父关系；不出现在公开消息协议中。

    父运行在同一接受事务中 fencing，子运行模式、来源和父快照在提交前固定，
    这样 Worker 无法在父标记写入前抢先开始，也不能把模拟子运行升级为正式运行。
    """

    claim: RunClaim
    node_id: str
    mode: str

    def __post_init__(self) -> None:
        if self.mode not in {
            "WORKFLOW",
            "SIMULATION",
            "AGENT_SIMULATION",
            "AGENT_REPLAY",
            "REPLAY",
        }:
            raise ValueError("Workflow 子 Agent 模式无效")


class ConversationService:
    """每个方法拥有短事务，不跨模型调用保留行锁。"""

    def __init__(self, database: Database, settings: Settings, *, metrics: MetricsRecorder | None = None) -> None:
        self.database, self.settings = database, settings
        self.runs = RunService(database, settings, metrics=metrics)

    @staticmethod
    async def thread(session: AsyncSession, thread_id: str, actor: Actor, lock: bool = False) -> AgentThread:
        """会话按 tenant+actor 双重隔离，租户管理员也不隐式读取他人聊天。"""
        actor.require(Permission.READ)
        query = select(AgentThread).where(AgentThread.uid == parse_public_uid(thread_id),
            AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id)
        row = await session.scalar(query.with_for_update() if lock else query)
        return await ConversationService._checked_thread(session, row, actor)

    @staticmethod
    async def _checked_thread(session: AsyncSession, row: AgentThread | None, actor: Actor) -> AgentThread:
        """公开与内部定位共享所有权后的访问检查，禁止身份转换造成额外点查。"""
        if row is None:
            raise DomainError("THREAD_NOT_FOUND", "会话不存在", 404)
        await AgentProfileAccess.require_by_id(session, row.profile_id, actor)
        if row.purge_state != PurgeState.ACTIVE:
            raise DomainError("THREAD_PURGING" if row.purge_state == PurgeState.PURGING else "THREAD_PURGED",
                              "会话已冻结清理，请创建新会话；运行与审核审计证据保留", 410)
        return row

    @staticmethod
    async def thread_by_id(session: AsyncSession, internal_id: int, actor: Actor, lock: bool = False) -> AgentThread:
        """内部扩展直接使用数字父键并复用所有权校验，不回转公开 UUID。"""
        actor.require(Permission.READ)
        query = select(AgentThread).where(AgentThread.id == internal_id,
            AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id)
        row = await session.scalar(query.with_for_update() if lock else query)
        return await ConversationService._checked_thread(session, row, actor)

    @staticmethod
    async def extension(session: AsyncSession, run_uid: str) -> AgentRun | None:
        """公开运行身份只用于定位父 Run，扩展仍共享数字主键。"""
        return await session.scalar(select(AgentRun).join(Run, Run.id == AgentRun.run_id).where(Run.uid == parse_public_uid(run_uid)))

    async def create(
        self,
        command: CreateThreadCommand,
        actor: Actor,
        *,
        transaction: AsyncSession | None = None,
        external_bot: bool = False,
    ) -> JsonObject:
        """传入事务由调用方提交。创建服务端身份；Profile 锁串行同作用域创建，重试不追踪新发布指针。

        可选键只保存摘要，与原请求摘要及会话同事务提交。返回旧会话前仍检查
        当前访问权和清理状态；不锁旧会话，避免与发送的 thread→Profile 锁序反转。
        """
        actor.require(Permission.EXECUTE)
        if command.debug_revision:
            actor.require(Permission.EDIT)
        creation_key_digest = digest(command.idempotency_key) if command.idempotency_key else None
        creation_input_digest = digest(command.model_dump(mode="json")) if creation_key_digest else None
        async with (nullcontext(transaction) if transaction is not None else self.database.sessions.begin()) as session:
            profiles = AgentProfileService(session, self.settings)
            profile = await AgentProfileAccess.require(session, command.profile_id, actor, execution=True, lock=True)
            if creation_key_digest:
                previous = await session.scalar(select(AgentThread).where(
                    AgentThread.tenant_id == actor.tenant_id,
                    AgentThread.actor_id == actor.internal_id,
                    AgentThread.profile_id == profile.id,
                    AgentThread.creation_key_digest == creation_key_digest,
                ))
                if previous is not None:
                    previous = await self._checked_thread(session, previous, actor)
                    if previous.creation_input_digest != creation_input_digest:
                        raise DomainError("IDEMPOTENCY_CONFLICT", "创建标识已绑定不同会话请求", 409)
                    fixed = await profiles.revision(profile, previous.profile_revision) if previous.profile_revision else None
                    config = AgentConfigLoader.for_display(fixed.config) if fixed else None
                    return (await self.describe_threads(session, [(previous, config)]))[0]
            if command.published_revision is not None and command.debug_revision is not None:
                raise DomainError("WORKFLOW_AGENT_REVISION_INVALID", "已发布修订不能与草稿调试混用", 409)
            selected_revision = command.published_revision or command.debug_revision or profile.active_revision
            revision = await profiles.revision(profile, selected_revision or profile.revision)
            if command.published_revision is not None and not revision.published:
                raise DomainError("WORKFLOW_AGENT_NOT_PUBLISHED", "Workflow 只能使用已发布 Agent 修订", 409)
            config = AgentConfigLoader.load(revision.config, revision.schema_version).config
            context = command.policy_context
            if context and command.policy_id and context.policy_id != command.policy_id:
                raise DomainError("POLICY_CONTEXT_MISMATCH", "策略上下文与 policy_id 不一致", 409)
            if context is None and command.policy_id:
                context = AgentPolicyContext(policy_id=command.policy_id)
            if (
                not external_bot
                and context is None
                and config.basic
                and config.basic.default_policy_id
            ):
                context = AgentPolicyContext(policy_id=config.basic.default_policy_id)
            await self.validate_policy_context(session, context, config, actor)
            row = AgentThread(uid=new_id(), tenant_id=actor.tenant_id, actor_id=actor.internal_id,
                profile_id=profile.id, profile_revision=selected_revision, title=command.title, policy_id=await session.scalar(select(Policy.id).where(Policy.uid == parse_public_uid(context.policy_id), Policy.tenant_id == actor.tenant_id)) if context else None,
                policy_context=context.model_dump(mode="json") if context else None,
                creation_key_digest=creation_key_digest, creation_input_digest=creation_input_digest)
            session.add(row)
            await session.flush()
            return (await self.describe_threads(session, [(row, config)]))[0]

    async def validate_policy_context(self, session: AsyncSession, context: AgentPolicyContext | None,
                                      config: AgentConfig, actor: Actor) -> None:
        """创建及每轮接受时重新核验租户、资源范围与所见修订；不静默追踪最新草稿。"""
        if context is None:
            return
        actor.require(Permission.READ)
        if not AgentPolicyAccess.permits(config, context.policy_id):
            raise DomainError("AGENT_RESOURCE_DENIED", "当前策略不在 Agent 资源范围内", 403)
        rules = RuleService(session, self.settings, autocommit=False)
        policy = await rules.require_policy(context.policy_id, actor, lock=True)
        if context.change_id:
            change = await rules.get(context.change_id, actor)
            if change.policy_id != policy.id:
                raise DomainError("POLICY_CONTEXT_MISMATCH", "候选不属于所选策略", 409)
            if change.revision != context.expected_revision:
                raise DomainError("REVISION_CONFLICT", "草稿已变化，请刷新后重新发送", 409)

    async def list(self, query: ThreadListQuery, actor: Actor) -> JsonObject:
        """分页及精确编号只读取本人可见会话；编号过滤不替代任何身份边界。"""
        actor.require(Permission.READ)
        async with self.database.sessions() as session:
            predicate = [AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id,
                         AgentThread.purge_state == PurgeState.ACTIVE,
                         select(AgentProfile.id).where(AgentProfile.id == AgentThread.profile_id,
                             AgentProfileAccess.visible_condition(actor)).exists()]
            if query.profile_id:
                predicate.append(AgentThread.profile_id == select(AgentProfile.id).where(AgentProfile.uid == parse_public_uid(query.profile_id)).scalar_subquery())
            if query.thread_id:
                predicate.append(AgentThread.uid == parse_public_uid(query.thread_id))
            if query.policy_id:
                predicate.append(AgentThread.policy_id == select(Policy.id).where(Policy.uid == parse_public_uid(query.policy_id)).scalar_subquery())
            if query.change_id:
                predicate.append(AgentThread.policy_context["change_id"].as_string() == query.change_id)
            total = await session.scalar(select(func.count()).select_from(AgentThread).where(*predicate))
            # 同页一次连接查询固定配置，避免逐会话查询；未绑定旧会话不猜测当前生效版本。
            rows = (await session.execute(select(AgentThread, AgentProfileRevision.config)
                .outerjoin(AgentProfileRevision, (AgentProfileRevision.profile_id == AgentThread.profile_id)
                    & (AgentProfileRevision.revision == AgentThread.profile_revision))
                .where(*predicate).order_by(AgentThread.created_at.desc(), AgentThread.id.desc())
                .offset(query.offset).limit(query.limit))).all()
            return JSON_OBJECT_ADAPTER.validate_python({"items": await self.describe_threads(session, [(row, AgentConfigLoader.for_display(raw)) for row, raw in rows]), "total": total or 0})

    async def send(
        self,
        thread_id: str,
        command: SendMessageCommand,
        actor: Actor,
        *,
        workflow_parent: WorkflowParentBinding | None = None,
        transaction: AsyncSession | None = None,
        bot_context: JsonObject | None = None,
        bot_deadline: int | None = None,
    ) -> JsonObject:
        """原子接受消息及显式调试采用；已接受运行与恢复始终使用原快照。

        Bot 上下文只由受信应用服务注入，传入事务时由调用方提交后唤醒。查重先于版本 CAS：响应丢失后的原请求仍返回原运行。未显式提供所见版本
        保持旧协议；调试采用不更换 thread 或 checkpoint generation。
        """
        actor.require(Permission.EXECUTE)
        input_digest = digest(command.idempotency_payload())
        async with (nullcontext(transaction) if transaction is not None else self.database.sessions.begin()) as session:
            if workflow_parent is not None:
                # 父 fence、子运行、父快照和应用固定授权必须同事务提交，
                # 防止 Worker 在两阶段写入之间抢先领取子运行。
                await self.runs.lock_attempt(session, workflow_parent.claim)
            thread = await self.thread(session, thread_id, actor, lock=True)
            if bot_context is None:
                from agent_platform.modules.bots.access import require_unmanaged_thread

                await require_unmanaged_thread(session, thread.id)
            previous = await session.scalar(select(AgentRun).where(AgentRun.thread_id == thread.id,
                AgentRun.request_key == command.idempotency_key))
            if previous:
                if previous.input_digest != input_digest:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "消息标识已绑定不同内容", 409)
                if workflow_parent is not None:
                    row = await session.scalar(
                        select(Run).where(
                            Run.id == previous.run_id,
                            Run.tenant_id == actor.tenant_id,
                        ).with_for_update()
                    )
                    if row is None:
                        raise DomainError("WORKFLOW_CHILD_MISSING", "Agent 子运行不可用", 404)
                    await self._bind_workflow_child(session, row, workflow_parent)
                return await self._describe_run(session, previous)
            await self._release_terminal_locked(session, thread)
            if thread.active_run_id:
                raise DomainError("THREAD_BUSY", "上一轮尚未结束或等待恢复，请先处理当前运行", 409)
            profiles = AgentProfileService(session, self.settings)
            profile = await AgentProfileAccess.require_by_id(session, thread.profile_id, actor, lock=True)
            previous_revision = thread.profile_revision
            revision_number = self._message_revision(thread, command, actor)
            if not revision_number:
                raise DomainError("THREAD_PROFILE_REQUIRED", "会话尚未绑定配置，请显式采用已发布版本或选择草稿调试修订", 409)
            external_bot = bool(bot_context and bot_context.get("external") is True)
            snapshot = await profiles.snapshot(
                profile,
                revision_number,
                actor,
                debug=bool(command.debug_revision),
                external_bot=external_bot,
            )
            config = AgentConfigLoader.load(snapshot["config"]).config
            thread.profile_revision = revision_number
            stored_context = AgentPolicyContext.model_validate(thread.policy_context) if thread.policy_context else (
                AgentPolicyContext(policy_id=await session.scalar(select(Policy.uid).where(Policy.id == thread.policy_id))) if thread.policy_id else None)
            context = None if external_bot else command.policy_context or stored_context
            if command.policy_context and (stored_context is None or
                    (command.policy_context.policy_id, command.policy_context.change_id) != (stored_context.policy_id, stored_context.change_id)):
                raise DomainError("POLICY_CONTEXT_MISMATCH", "切换策略或候选需要新建会话", 409)
            await self.validate_policy_context(session, context, config, actor)
            if context:
                thread.policy_context = context.model_dump(mode="json")
            inputs: JsonObject = {"input": command.content, "policy_id": context.policy_id if context else None, "thread_id": thread.uid}
            if context:
                inputs["policy_context"] = context.model_dump(mode="json")
            value = PromptInput(content=command.content, structured_input=command.structured_input)
            PromptContractService.input(config, value)
            if command.structured_input is not None:
                inputs["structured_input"] = command.structured_input
            if bot_context is not None:
                snapshot["bot_context"] = bot_context
            row = await self.runs.accept_generic(
                session,
                GenericRunCommand(
                    kind="AGENT",
                    mode=(workflow_parent.mode if workflow_parent is not None
                          else "DEBUG" if command.debug_revision else "CHAT"),
                    request_id=digest({"thread_id": thread.uid, "key": command.idempotency_key}),
                    scenario=config.basic.scenario,
                    payload=inputs,
                    snapshot=snapshot,
                    policy_id=context.policy_id if context else None,
                    deadline_seconds=min(bot_deadline, config.execution.timeout_seconds or bot_deadline) if bot_deadline else config.execution.timeout_seconds,
                ),
                actor,
                origin=(
                    RunOrigin(kind=RunSourceKind.UNKNOWN, run_id=workflow_parent.claim.run_id)
                    if workflow_parent is not None
                    else None
                ),
            )
            if workflow_parent is not None:
                await self._bind_workflow_child(session, row, workflow_parent)
            extension = AgentRun(run_id=row.id, thread_id=thread.id, request_key=command.idempotency_key,
                input_digest=input_digest, profile_revision=revision_number, event_sequence=0, writer_stopped=True)
            session.add(extension)
            session.add(AgentMessage(thread_id=thread.id, run_id=row.id, role="user", content=PromptContractService.projection(value)))
            thread.active_run_id = row.id
            if previous_revision != revision_number:
                record_audit(session, actor, AuditEvent(action="agent.thread.profile.adopt", resource_id=thread.uid,
                    payload={"previous_revision": previous_revision, "profile_revision": revision_number,
                             "reason": "发送当前修订调试", "run_id": row.uid}))
            record_audit(session, actor, AuditEvent(action="agent.message.accept", resource_id=row.uid,
                payload={"thread_id": thread.uid, "profile_revision": revision_number}))
            await session.flush()
            result = await self._describe_run(session, extension)
        if transaction is None:
            self.database.wake_run(row.kind, row.uid)
        return result

    @staticmethod
    async def _bind_workflow_child(
        session: AsyncSession, row: Run, binding: WorkflowParentBinding
    ) -> None:
        """在子 Agent 接受事务中固定父关系、模式期限和应用授权。"""
        if row.tenant_id != binding.claim.context.tenant_id:
            raise DomainError("WORKFLOW_CONTEXT_MISMATCH", "Workflow 子运行租户不一致", 409)
        parent_id = binding.claim.internal_id
        if row.source_run_id not in {None, parent_id}:
            raise DomainError("WORKFLOW_PARENT_INVALID", "Agent 子运行已有其他父关系", 409)
        row.source_run_id = parent_id
        marker = await session.scalar(
            select(RunSnapshot)
            .where(RunSnapshot.run_id == row.id, RunSnapshot.snapshot_key == "workflow:parent")
            .with_for_update()
        )
        if marker is None:
            session.add(
                RunSnapshot(
                    run_id=row.id,
                    snapshot_key="workflow:parent",
                    attempt=0,
                    payload={"run_id": binding.claim.run_id, "node_id": binding.node_id},
                )
            )
        elif marker.payload.get("run_id") != binding.claim.run_id or marker.payload.get("node_id") != binding.node_id:
            raise DomainError("WORKFLOW_PARENT_INVALID", "Agent 子运行父证据不一致", 409)
        deadlines = [value for value in (binding.claim.context.deadline, row.deadline) if value is not None]
        if deadlines:
            from agent_platform.bootstrap.database import aware

            row.deadline = min(aware(value) for value in deadlines)
        await ApplicationExecutionGuard.propagate_to_workflow_child(
            session, binding.claim.internal_id, row
        )

    @staticmethod
    def _message_revision(thread: AgentThread, command: SendMessageCommand, actor: Actor) -> int | None:
        """只在已有运行停写后选择下一轮版本，草稿采用必须带所见版本 CAS。"""
        if command.debug_revision is None:
            return thread.profile_revision
        actor.require(Permission.EDIT)
        if command.expected_profile_revision is not None:
            if thread.profile_revision != command.expected_profile_revision:
                raise DomainError("THREAD_PROFILE_CONFLICT", "会话配置已变化，请刷新后重试", 409)
            return command.debug_revision
        if thread.profile_revision not in {None, command.debug_revision}:
            raise DomainError("THREAD_PROFILE_CONFLICT", "会话已绑定另一修订；调试新修订须同时提交所见会话修订", 409)
        return thread.profile_revision

    async def adopt_profile_revision(self, thread_id: str, command: AdoptProfileRevisionCommand, actor: Actor) -> JsonObject:
        """停写后显式采用已发布版本；CAS 防止并发选择，恢复仍使用原 run 快照。"""
        actor.require(Permission.EXECUTE)
        async with self.database.sessions.begin() as session:
            thread = await self.thread(session, thread_id, actor, lock=True)
            from agent_platform.modules.bots.access import require_unmanaged_thread

            await require_unmanaged_thread(session, thread.id)
            await self._release_terminal_locked(session, thread)
            if thread.active_run_id:
                raise DomainError("THREAD_BUSY", "请先结束当前运行并确认停写，再采用新配置", 409)
            if thread.profile_revision != command.expected_profile_revision:
                raise DomainError("THREAD_PROFILE_CONFLICT", "会话配置已变化，请刷新后重试", 409)
            profiles = AgentProfileService(session, self.settings)
            profile = await AgentProfileAccess.require_by_id(session, thread.profile_id, actor, lock=True)
            if thread.profile_revision is None:
                raise DomainError("THREAD_PROFILE_REQUIRED", "此会话缺少固定配置，请新建会话", 409)
            current = await profiles.revision(profile, thread.profile_revision)
            AgentConfigLoader.load(current.config, current.schema_version)
            snapshot = await profiles.snapshot(profile, command.revision, actor)
            config = AgentConfigLoader.load(snapshot["config"]).config
            context = AgentPolicyContext.model_validate(thread.policy_context) if thread.policy_context else (
                AgentPolicyContext(policy_id=await session.scalar(select(Policy.uid).where(Policy.id == thread.policy_id))) if thread.policy_id else None)
            # 升级只校验候选归属和权限；发送时再次验证用户所见 revision。
            if context:
                rules = RuleService(session, self.settings, autocommit=False)
                await rules.require_policy(context.policy_id, actor, lock=True)
                if not AgentPolicyAccess.permits(config, context.policy_id):
                    raise DomainError("AGENT_RESOURCE_DENIED", "新配置未授权当前策略", 403)
            previous = thread.profile_revision
            thread.profile_revision = command.revision
            record_audit(session, actor, AuditEvent(action="agent.thread.profile.adopt", resource_id=thread.uid,
                payload={"previous_revision": previous, "profile_revision": command.revision, "reason": command.reason}))
            await session.flush()
            return (await self.describe_threads(session, [(thread, config)]))[0]

    async def messages(self, thread_id: str, actor: Actor, offset: int, limit: int) -> JsonObject:
        """消息带固定run归属供显示去重；不能由此推断运行状态或重建checkpoint。"""
        async with self.database.sessions() as session:
            thread = await self.thread(session, thread_id, actor)
            total = await session.scalar(select(func.count()).select_from(AgentMessage).where(AgentMessage.thread_id == thread.id))
            rows = (await session.execute(select(AgentMessage, Run.uid).join(Run, Run.id == AgentMessage.run_id).where(AgentMessage.thread_id == thread.id)
                .order_by(AgentMessage.created_at, AgentMessage.id).offset(offset).limit(limit))).all()
            return {"items": [{"id": row.uid, "run_id": run_uid, "role": row.role, "content": row.content,
                "created_at": row.created_at.replace(tzinfo=UTC).isoformat()} for row, run_uid in rows], "total": total or 0}

    async def message_page(self, thread_id: str, query: AgentMessagePageQuery, actor: Actor) -> AgentMessagePage:
        """授权后按不可变(created_at,id)读取有界页；外会话游标与不存在游标统一拒绝。

        默认反向取尾页，before反向取相邻旧页，after正向补新消息，返回前统一升序。
        count只统计授权会话索引范围，正文查询使用现有thread_created索引和limit+1；
        不用客户端时间、offset推测边界，也不锁定或修改消息、会话与运行。
        """
        async with self.database.sessions() as session:
            thread = await self.thread(session, thread_id, actor)
            statement = select(AgentMessage, Run.uid).join(Run, Run.id == AgentMessage.run_id).where(AgentMessage.thread_id == thread.id)
            cursor_uid = query.before or query.after
            preview_run_ids: set[int] = set()
            if cursor_uid is not None:
                cursor = (await session.execute(select(AgentMessage.id, AgentMessage.created_at, AgentMessage.run_id).where(
                    AgentMessage.thread_id == thread.id, AgentMessage.uid == parse_public_uid(cursor_uid)))).one_or_none()
                if cursor is None:
                    raise DomainError("MESSAGE_CURSOR_INVALID", "消息游标不属于当前会话或已不存在", 404)
                if query.after:
                    # 失败、取消或纯工具完成不一定新增助手消息；空增量页仍要补齐锚点运行的过程正文。
                    preview_run_ids.add(cursor.run_id)
                    statement = statement.where(or_(AgentMessage.created_at > cursor.created_at,
                        and_(AgentMessage.created_at == cursor.created_at, AgentMessage.id > cursor.id)))
                else:
                    statement = statement.where(or_(AgentMessage.created_at < cursor.created_at,
                        and_(AgentMessage.created_at == cursor.created_at, AgentMessage.id < cursor.id)))
            total = await session.scalar(select(func.count()).select_from(AgentMessage).where(AgentMessage.thread_id == thread.id))
            statement = statement.order_by(AgentMessage.created_at, AgentMessage.id) if query.after else statement.order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
            rows = list_type((await session.execute(statement.limit(query.limit + 1))).all())
            has_more = len(rows) > query.limit
            rows = rows[:query.limit]
            if not query.after:
                rows.reverse()
            items = [AgentMessageView(id=row.uid, run_id=run_uid, role=row.role, content=row.content,
                                      created_at=row.created_at.replace(tzinfo=UTC)) for row, run_uid in rows]
            preview_run_ids.update(row.run_id for row, _ in rows)
            return AgentMessagePage(items=items, total=total or 0, has_more=has_more,
                reply_previews=await reply_previews(session, thread.id, preview_run_ids),
                before_cursor=items[0].id if has_more and not query.after else None)

    async def get_run(self, run_id: str, actor: Actor) -> JsonObject:
        """Agent 明细必须同时通过会话所有权验证。"""
        async with self.database.sessions() as session:
            extension = await self.extension(session, run_id)
            if extension is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            await self.thread_by_id(session, extension.thread_id, actor)
            return await self._describe_run(session, extension)

    async def cancel(self, run_id: str, actor: Actor) -> JsonObject:
        """先撤销令牌，已执行的 thread 需等本地执行器确认退出。"""
        from agent_platform.modules.bots.cancellation import Cancellation

        managed = await Cancellation(self.database, actor, self.runs).run(run_id)
        if managed is not None:
            return managed
        await self.get_run(run_id, actor)
        await self.runs.cancel(run_id, actor)
        async with self.database.sessions.begin() as session:
            extension = await self.extension(session, run_id)
            if extension is not None:
                thread = await self.thread_by_id(session, extension.thread_id, actor, lock=True)
                await self._release_terminal_locked(session, thread)
        return await self.get_run(run_id, actor)

    async def resume(self, run_id: str, command: ResumeAgentCommand, actor: Actor, *, transaction: AsyncSession | None = None, bot_answer: str | None = None) -> JsonObject:
        """在同一事务核对所见批次并恢复。publish 必须已有匹配内容的人工审批。"""
        if actor.kind != "human":
            raise DomainError("HUMAN_REQUIRED", "人工中断只能由登录用户恢复", 403)
        async with (nullcontext(transaction) if transaction is not None else self.database.sessions.begin()) as session:
            extension = await self.extension(session, run_id)
            if extension is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            thread = await self.thread_by_id(session, extension.thread_id, actor, lock=True)
            if thread.active_run_id != extension.run_id or not extension.writer_stopped:
                raise DomainError("WRITER_NOT_STOPPED", "尚未确认旧执行器退出，不能恢复", 409)
            await AgentProfileAccess.require_by_id(session, thread.profile_id, actor, execution=True, lock=True)
            run = await session.get(Run, extension.run_id, with_for_update=True)
            if run is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            if command.expected_attempt is not None and (
                run.attempt != command.expected_attempt or run.status != RunStatus.WAITING_APPROVAL
            ):
                raise DomainError("APPROVAL_ATTEMPT_CONFLICT", "待确认操作已变更，请刷新后查看当前运行。", 409)
            # 自由文本只能回答单个角色问题，不得转换为任意工具批准或批量批准。
            batch = (run.pause_payload or {}).get("interrupts", [])
            questions = [item for item in batch if isinstance(item, dict) and "bot_question" in item]
            if questions or bot_answer is not None:
                if len(questions) != 1 or len(batch) != 1 or not bot_answer or transaction is None:
                    raise DomainError("BOT_DECISION_REQUIRED", "请在角色任务中回答当前问题", 409)
            if command.decision == "approve":
                await self._validate_reviews(session, run, command, actor)
            config = AgentConfigLoader.load(run.bundle["config"]).config
            bindings = (run.pause_payload or {}).get("interrupt_bindings", {})
            resumed = await self.runs.resume_in_transaction(session, run_id, actor, config.execution.timeout_seconds)
            extension.resume_payload = {"decision": command.decision, "review_id": command.review_id,
                "checkpoint_id": extension.checkpoint_id,
                "interrupt_bindings": bindings}
            if bot_answer is not None:
                extension.resume_payload["bot_answer"] = bot_answer
            # 恢复只是重新排队；新执行器须先持有效 fencing 注册自身，再置为 False。
            # 这样等待态或恢复排队态取消不依赖一个尚不存在的执行器释放占用。
            result = await self._describe_run(session, extension)
        if transaction is None:
            self.database.wake_run(resumed.kind, resumed.uid)
        return result

    @staticmethod
    async def _validate_reviews(session: AsyncSession, run: Run, command: ResumeAgentCommand, actor: Actor) -> None:
        from agent_platform.modules.changes.models import (
            Change,
            ChangeStatus,
            Review,
            ReviewDecision,
        )
        for interruption in (run.pause_payload or {}).get("interrupts", []):
            for action in interruption.get("action_requests", []):
                if action.get("name") != "rules_publish":
                    continue
                change_id = action.get("args", {}).get("change_id")
                if not change_id and run.inputs.get("policy_context"):
                    # SDK 中断发生在工具入口补全参数之前；只用运行的可信固定上下文。
                    context = AgentPolicyContext.model_validate(run.inputs["policy_context"])
                    change_id = context.change_id
                change = await session.scalar(select(Change).where(Change.uid == parse_public_uid(change_id) if isinstance(change_id, str) else Change.uid.is_(None), Change.tenant_id == actor.tenant_id))
                if change is None or change.status != ChangeStatus.APPROVED or not change.check_report:
                    raise DomainError("APPROVAL_REQUIRED", "请先在审核页面批准对应规则版本", 409)
                query = select(Review).where(Review.change_id == change.id, Review.revision == change.revision,
                                            Review.content_digest == change.content_digest,
                                            Review.decision == ReviewDecision.APPROVE,
                                            Review.base_version == change.base_version,
                                            Review.report_digest == digest(change.check_report))
                if command.review_id:
                    query = query.where(Review.uid == parse_public_uid(command.review_id))
                if await session.scalar(query) is None:
                    raise DomainError("APPROVAL_REQUIRED", "请先在审核页面批准对应规则版本", 409)

    async def accept_scheduled(self, session: AsyncSession, command: ScheduledAgentInput, actor: Actor) -> Run:
        """计划事务接受独立会话；用户值与可信窗口分离，不提交或等待模型。"""
        profile_id, profile_revision = command.profile_id, command.profile_revision
        content, request_id, policy_id = command.content, command.request_id, command.policy_id
        timeout_seconds, max_attempts = command.timeout_seconds, command.max_attempts
        actor.require(Permission.EXECUTE)
        profiles = AgentProfileService(session, self.settings)
        profile = await profiles.get(profile_id, actor, lock=True)
        snapshot = await profiles.snapshot(profile, profile_revision, actor)
        config = AgentConfigLoader.load(snapshot["config"]).config
        policy_id = policy_id or (config.basic.default_policy_id if config.basic else None)
        context = AgentPolicyContext(policy_id=policy_id) if policy_id else None
        await self.validate_policy_context(session, context, config, actor)
        # 分析模式只收紧新快照的工具集合，不把有效视图的新增默认值写入历史协议。
        raw = JSON_OBJECT_ADAPTER.validate_python(deepcopy(snapshot["config"]))
        raw_tools = JSON_OBJECT_ADAPTER.validate_python(raw.get("tools", {}))
        raw_tools["builtin"] = [name for name in STRING_LIST_ADAPTER.validate_python(raw_tools.get("builtin", [])) if name != "rules.publish"]
        raw_tools["mcp_connections"] = []
        raw_execution = JSON_OBJECT_ADAPTER.validate_python(raw["execution"])
        raw_execution["interrupt_tools"] = [name for name in config.extra_interrupt_tools if name != "rules.publish"]
        raw["execution"] = raw_execution
        raw["tools"] = raw_tools
        snapshot["config"] = raw
        snapshot["mcps"] = []
        thread = AgentThread(uid=new_id(), tenant_id=actor.tenant_id, actor_id=actor.internal_id,
            profile_id=profile.id, profile_revision=profile_revision, title="定时分析", policy_id=await session.scalar(select(Policy.id).where(Policy.uid == parse_public_uid(policy_id), Policy.tenant_id == actor.tenant_id)) if policy_id else None,
            policy_context=context.model_dump(mode="json") if context else None)
        session.add(thread)
        await session.flush()
        value = PromptInput(content=content, structured_input=command.structured_input)
        inputs: JsonObject = {"input": content, "policy_id": policy_id, "thread_id": thread.uid,
                             **({"policy_context": context.model_dump(mode="json")} if context else {})}
        PromptContractService.input(config, value)
        if command.structured_input is not None:
            inputs["structured_input"] = command.structured_input
        if command.schedule_context is not None:
            inputs["schedule_context"] = command.schedule_context
        run = await self.runs.accept_generic(session, GenericRunCommand(kind="AGENT", mode="ANALYSIS",
            request_id=request_id, scenario=config.basic.scenario if config.basic else f"agent.analysis.{profile_id}",
            payload=inputs, snapshot=snapshot,
            policy_id=policy_id, deadline_seconds=(min(timeout_seconds, config.execution.timeout_seconds)
                if config.execution.timeout_seconds is not None else timeout_seconds), max_attempts=max_attempts), actor)
        # 外层调度唯一触发键负责去重，重复 request 应在创建 thread 之前返回已有触发。
        thread.active_run_id = run.id
        session.add(AgentRun(run_id=run.id, thread_id=thread.id, request_key=request_id,
            input_digest=digest(inputs), profile_revision=profile_revision, event_sequence=0, writer_stopped=True))
        session.add(AgentMessage(thread_id=thread.id, run_id=run.id, role="user", content=PromptContractService.projection(value)))
        await session.flush()
        return run

    @staticmethod
    async def _describe_run(session: AsyncSession, extension: AgentRun) -> JsonObject:
        row = await session.get(Run, extension.run_id, options=[load_only(
            Run.uid, Run.status, Run.result, Run.error, Run.attempt, Run.pause_payload, Run.request_trace_id
        )])
        if row is None:
            raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
        thread_uid = await session.scalar(select(AgentThread.uid).where(AgentThread.id == extension.thread_id))
        detail: JsonObject = {"id": row.uid, "run_id": row.uid, "thread_id": thread_uid,
            "status": row.status, "profile_revision": extension.profile_revision,
            "writer_stopped": extension.writer_stopped, "result": row.result, "error": row.error}
        # 只返回首次受理时的服务端追踪号，历史任务和非 HTTP 运行可以没有该值。
        if row.request_trace_id:
            detail["request_trace_id"] = row.request_trace_id
        if row.status == RunStatus.WAITING_APPROVAL:
            approval = pending_approval(row.attempt, row.pause_payload, extension.tool_catalog)
            detail["pending_approval"] = approval.model_dump(mode="json", exclude_defaults=True)
        return detail

    async def notify(self, run_id: str) -> None:
        """仅在持久事件或状态的事务退出后唤醒读取端。"""
        if self.database.agent_publisher is not None:
            await self.database.agent_publisher(run_id)

    async def append_event(self, claim: RunClaim, event_type: str, payload: JsonObject) -> None:
        """先 fencing 再分配序号，不允许取消后的迟到内容被接受。"""
        check_size(payload, self.settings.payload_max_bytes)
        async with self.database.sessions.begin() as session:
            await self.runs.lock_attempt(session, claim)
            extension = await session.scalar(select(AgentRun).where(AgentRun.run_id == claim.internal_id).with_for_update())
            if extension is None:
                raise DomainError("RUN_NOT_FOUND", "Agent 运行不存在", 404)
            extension.event_sequence += 1
            session.add(AgentEvent(run_id=claim.internal_id, sequence=extension.event_sequence, type=event_type, payload=payload))
        await self.notify(claim.run_id)

    @staticmethod
    async def _release_terminal_locked(session: AsyncSession, thread: AgentThread) -> bool:
        """调用方先锁 thread；只有从未领取或已确认停写的终态可以安全释放。"""
        if thread.active_run_id is None:
            return False
        run = await session.scalar(select(Run).where(Run.id == thread.active_run_id).with_for_update())
        extension = await session.get(AgentRun, thread.active_run_id, populate_existing=True)
        if (run is None or extension is None or run.status not in TERMINAL_STATUSES
                or (run.attempt > 0 and not extension.writer_stopped)):
            return False
        extension.writer_stopped = True
        extension.resume_payload = None
        if run.status != RunStatus.SUCCEEDED:
            # 取消/失败的图可能仍有 pending writes；下一轮不继承未完成工具。
            # 仅在释放 active 指针时递增一次，重复补偿不会再次改变代际。
            thread.checkpoint_generation += 1
        thread.active_run_id = None
        return True

    async def release_run_thread(self, run_id: int) -> None:
        """仅释放当前运行仍占用的会话。并发补偿跳锁时交给下一轮。"""
        async with self.database.sessions.begin() as session:
            thread = await session.scalar(
                select(AgentThread).where(AgentThread.active_run_id == run_id)
                .with_for_update(skip_locked=True)
            )
            if thread is not None:
                await self._release_terminal_locked(session, thread)

    async def reconcile_terminal(self, limit: int = 100) -> int:
        """补偿排队超时及等待态取消；永不推断失联进程已退出。"""
        async with self.database.sessions() as session:
            identifiers = (await session.scalars(select(AgentThread.id)
                .join(Run, Run.id == AgentThread.active_run_id)
                .join(AgentRun, AgentRun.run_id == Run.id)
                .where(AgentThread.active_run_id.is_not(None), Run.status.in_(TERMINAL_STATUSES), or_(Run.attempt == 0, AgentRun.writer_stopped.is_(True)))
                .order_by(AgentThread.id).limit(max(1, min(limit, 1000))))).all()
        released = 0
        for thread_id in identifiers:
            async with self.database.sessions.begin() as session:
                thread = await session.scalar(select(AgentThread).where(AgentThread.id == thread_id)
                                              .with_for_update(skip_locked=True))
                if thread is not None:
                    released += int(await self._release_terminal_locked(session, thread))
        return released

    @staticmethod
    async def describe_threads(session: AsyncSession, rows: list_type[tuple[AgentThread, AgentConfig | None]]) -> list_type[JsonObject]:
        """同页按父键集合批量投影公开身份，避免逐行查 Profile/Policy/Run。"""
        if not rows:
            return []
        profile_ids = {row.profile_id for row, _ in rows}
        policy_ids = {row.policy_id for row, _ in rows if row.policy_id is not None}
        run_ids = {row.active_run_id for row, _ in rows if row.active_run_id is not None}
        profile_rows = (await session.execute(select(AgentProfile.id, AgentProfile.uid, AgentProfile.name).where(AgentProfile.id.in_(profile_ids)))).all()
        profiles = {identifier: uid for identifier, uid, _ in profile_rows}
        profile_names = {identifier: name for identifier, _, name in profile_rows}
        policies = {identifier: uid for identifier, uid in await session.execute(select(Policy.id, Policy.uid).where(Policy.id.in_(policy_ids)))} if policy_ids else {}
        runs = {identifier: uid for identifier, uid in await session.execute(select(Run.id, Run.uid).where(Run.id.in_(run_ids)))} if run_ids else {}
        # 一次聚合当前页的最新运行；终态释放占用后仍可恢复展示，不与活动控制混用。
        latest_ids = (select(AgentRun.thread_id, func.max(AgentRun.run_id).label("run_id"))
            .where(AgentRun.thread_id.in_([row.id for row, _ in rows]))
            .group_by(AgentRun.thread_id).subquery())
        latest_runs = {thread_id: (uid, status) for thread_id, uid, status in await session.execute(
            select(latest_ids.c.thread_id, Run.uid, Run.status).join(Run, Run.id == latest_ids.c.run_id))}
        items: list[JsonObject] = []
        for row, config in rows:
            prompt = config.prompt if config else None
            items.append({"id": row.uid, "profile_id": profiles[row.profile_id], "title": row.title,
                "policy_id": policies.get(row.policy_id) if row.policy_id is not None else None,
                "profile_revision": row.profile_revision,
                "prompt_protocol_version": prompt.protocol_version if prompt else None,
                "input_mode": prompt.input_mode if prompt else None,
                "profile_notice": None if config else "此会话不能继续发送，请新建会话",
                "policy_context": row.policy_context,
                "context_notice": None if row.policy_context else "此会话未绑定候选，请明确选择目标；不会自动选取最新草稿",
                "active_run_id": runs.get(row.active_run_id) if row.active_run_id is not None else None,
                "latest_run_id": latest_runs[row.id][0] if row.id in latest_runs else None,
                "latest_run_status": latest_runs[row.id][1] if row.id in latest_runs else None,
                "profile_name": profile_names[row.profile_id],
                "created_at": row.created_at.replace(tzinfo=UTC).isoformat()})
        return items
