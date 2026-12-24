"""运行中纠正收件箱：复用私人消息、不可变事件与SDK游标，不创建第二套运行状态。

HTTP受理与终态竞争同一Run行锁；SDK只在模型边界读取，工具执行期间不打断。
消息、幂等摘要、受理事件和审计同事务提交。应用事件仅确认已持久化的图游标。
"""
from dataclasses import dataclass
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentEvent, AgentMessage, AgentRun
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.agents.steering_contracts import (
    SteerAgentCommand,
    SteeringLimits,
    SteeringMessagePage,
    SteeringMessageView,
    SteeringStatus,
)
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunStatus
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


@dataclass(frozen=True, kw_only=True)
class SteeringInput:
    """按受理事件序号排序的用户输入；公开消息ID也用于SDK幂等合并。"""

    sequence: int
    message_id: str
    content: str


@dataclass(frozen=True, kw_only=True)
class SteeringBatch:
    """观察游标与纠正正文分离，空收件箱也推进范围，避免重复扫描整轮事件。"""

    observed_sequence: int
    inputs: tuple[SteeringInput, ...]


class AgentSteeringService:
    """所有数据库操作使用短事务；消息序号和游标永远限定于一个固定运行。"""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def accept(self, run_id: str, command: SteerAgentCommand, actor: Actor) -> SteeringMessageView:
        """原子受理；最终提交先获锁时拒绝新正文，同键重试仍可返回原事实。"""
        actor.require(Permission.EXECUTE)
        key_digest, input_digest = digest(command.idempotency_key), digest(command.content)
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.access import require_unmanaged_thread

            _, extension = await self._visible(session, run_id, actor)
            await require_unmanaged_thread(session, extension.thread_id)
            run, extension = await self._visible(session, run_id, actor, lock=True)
            identity = await session.scalar(select(Identity).where(
                Identity.id == actor.internal_id, Identity.uid == parse_public_uid(actor.id),
                Identity.tenant_id == actor.tenant_id))
            if identity is None:
                raise DomainError("IDENTITY_REVOKED", "身份不可用", 403)
            current = await AuthorizationReader(session).actor(identity)
            current.require(Permission.READ)
            current.require(Permission.EXECUTE)
            events = await self._queued(session, run.id)
            applied = await self._applied_through(session, run.id)
            previous = next((item for item in events if item.payload.get("request_key_digest") == key_digest), None)
            if previous is not None:
                if previous.payload.get("input_digest") != input_digest:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "纠正标识已绑定不同内容", 409)
                messages = await self._messages(session, run.id, [previous])
                return self._view(run, previous, messages, applied)
            if run.status not in {RunStatus.QUEUED, RunStatus.RUNNING}:
                raise DomainError("AGENT_STEERING_CLOSED", "当前运行已结束或正在等待人工处理，请保留内容并开始下一轮", 409)
            thread = await ConversationService.thread_by_id(session, extension.thread_id, current)
            if thread.active_run_id != run.id:
                raise DomainError("AGENT_STEERING_CLOSED", "当前运行已不占用此会话，请保留内容并刷新", 409)
            await AgentProfileAccess.require_by_id(session, thread.profile_id, current, execution=True)
            messages = await self._messages(session, run.id, events)
            if (len(events) >= SteeringLimits.MAX_MESSAGES or
                    sum(len(item.content.encode()) for item in messages.values()) + len(command.content.encode()) > SteeringLimits.MAX_TOTAL_BYTES):
                raise DomainError("AGENT_STEERING_LIMIT", "本轮纠正数量或累计内容已达上限，请等待下一轮", 409)
            message = AgentMessage(thread_id=extension.thread_id, run_id=run.id, role="user", content=command.content)
            session.add(message)
            await session.flush()
            event = self._append(session, extension, SteeringLimits.QUEUED_EVENT, {
                "message_id": message.uid, "request_key_digest": key_digest, "input_digest": input_digest})
            record_audit(session, current, AuditEvent(action="agent.steering.accept", resource_id=run.uid,
                payload={"message_id": message.uid, "thread_id": thread.uid}))
            await session.flush()
            return self._view(run, event, {message.uid: message}, applied)

    async def read(self, run_id: str, actor: Actor) -> SteeringMessagePage:
        """读取本人运行的有界列表；终态未获得加入确认标为not_applied，不自动重发。"""
        async with self.database.sessions() as session:
            run, _ = await self._visible(session, run_id, actor)
            events = await self._queued(session, run.id)
            messages = await self._messages(session, run.id, events)
            applied = await self._applied_through(session, run.id)
            return SteeringMessagePage(items=[self._view(run, item, messages, applied) for item in events], total=len(events))

    async def pending(self, claim: RunClaim, sequence: int) -> SteeringBatch:
        """模型边界读取；返回前复验活动fence和live权限，取消后不注入。"""
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.lock_attempt(session, claim)
            await AgentProfileAccess.require_run(session, claim, database=self.database)
            events = await self._queued(session, claim.internal_id, sequence)
            messages = await self._messages(session, claim.internal_id, events)
            extension = await session.get(AgentRun, claim.internal_id)
            if extension is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent运行扩展不存在", 409)
            return SteeringBatch(observed_sequence=extension.event_sequence,
                inputs=tuple(SteeringInput(sequence=event.sequence, message_id=self._message_id(event),
                    content=messages[self._message_id(event)].content) for event in events))

    async def acknowledge(self, claim: RunClaim, sequence: int) -> None:
        """只由模型包装层传入已保存checkpoint的游标；重复确认不会增加事件。"""
        if sequence <= 0:
            return
        async with self.database.sessions.begin() as session:
            from agent_platform.modules.bots.repository import lock_claim

            await lock_claim(session, claim)
            await RunService.lock_attempt(session, claim)
            await AgentProfileAccess.require_run(session, claim, database=self.database)
            if sequence <= await self._applied_through(session, claim.internal_id):
                return
            exists = await session.scalar(select(AgentEvent.id).where(AgentEvent.run_id == claim.internal_id,
                AgentEvent.type == SteeringLimits.QUEUED_EVENT, AgentEvent.sequence == sequence))
            if exists is None:
                raise DomainError("AGENT_STEERING_STATE", "纠正上下文游标与运行不一致", 409)
            extension = await session.get(AgentRun, claim.internal_id)
            if extension is None:
                raise DomainError("AGENT_RUN_MISSING", "Agent运行扩展不存在", 409)
            self._append(session, extension, SteeringLimits.APPLIED_EVENT, {"through_sequence": sequence})

    @staticmethod
    async def has_pending(session: AsyncSession, run_id: int, sequence: int) -> bool:
        """调用者已锁定Run；与最终结果提交共用事务，关闭最后响应的受理竞态。"""
        return await session.scalar(select(AgentEvent.id).where(AgentEvent.run_id == run_id,
            AgentEvent.type == SteeringLimits.QUEUED_EVENT, AgentEvent.sequence > sequence).limit(1)) is not None

    @staticmethod
    async def _visible(session: AsyncSession, run_id: str, actor: Actor, *, lock: bool = False) -> tuple[Run, AgentRun]:
        actor.require(Permission.READ)
        query = select(Run).where(Run.uid == parse_public_uid(run_id), Run.tenant_id == actor.tenant_id)
        run = await session.scalar(query.with_for_update() if lock else query)
        extension = await session.get(AgentRun, run.id) if run is not None else None
        if run is None or extension is None:
            raise DomainError("RUN_NOT_FOUND", "Agent运行不存在", 404)
        await ConversationService.thread_by_id(session, extension.thread_id, actor)
        return run, extension

    @staticmethod
    async def _queued(session: AsyncSession, run_id: int, sequence: int = 0) -> list[AgentEvent]:
        return list((await session.scalars(select(AgentEvent).where(AgentEvent.run_id == run_id,
            AgentEvent.type == SteeringLimits.QUEUED_EVENT, AgentEvent.sequence > sequence)
            .order_by(AgentEvent.sequence).limit(SteeringLimits.MAX_MESSAGES))).all())

    @staticmethod
    async def _applied_through(session: AsyncSession, run_id: int) -> int:
        event = await session.scalar(select(AgentEvent).where(AgentEvent.run_id == run_id,
            AgentEvent.type == SteeringLimits.APPLIED_EVENT).order_by(AgentEvent.sequence.desc()).limit(1))
        value = event.payload.get("through_sequence") if event is not None else None
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    @staticmethod
    def _message_id(event: AgentEvent) -> str:
        value = event.payload.get("message_id")
        if not isinstance(value, str):
            raise DomainError("AGENT_STEERING_STATE", "纠正消息引用不可用", 409)
        return value

    @classmethod
    async def _messages(cls, session: AsyncSession, run_id: int, events: list[AgentEvent]) -> dict[str, AgentMessage]:
        if not events:
            return {}
        identifiers = [cls._message_id(event) for event in events]
        messages = (await session.scalars(select(AgentMessage).where(
            AgentMessage.run_id == run_id, AgentMessage.uid.in_(identifiers)))).all()
        if len(messages) != len(identifiers):
            raise DomainError("AGENT_STEERING_STATE", "纠正消息正文不可用", 409)
        return {message.uid: message for message in messages}

    @classmethod
    def _view(cls, run: Run, event: AgentEvent, messages: dict[str, AgentMessage], applied: int) -> SteeringMessageView:
        message = messages[cls._message_id(event)]
        status = SteeringStatus.APPLIED if event.sequence <= applied else (
            SteeringStatus.NOT_APPLIED if run.status in TERMINAL_STATUSES else SteeringStatus.QUEUED)
        return SteeringMessageView(id=message.uid, run_id=run.uid, content=message.content, status=status,
            created_at=message.created_at.replace(tzinfo=UTC))

    @staticmethod
    def _append(session: AsyncSession, extension: AgentRun, kind: str, payload: JsonObject) -> AgentEvent:
        extension.event_sequence += 1
        event = AgentEvent(run_id=extension.run_id, sequence=extension.event_sequence, type=kind, payload=payload)
        session.add(event)
        return event
