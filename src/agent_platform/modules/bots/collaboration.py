"""同一拥有者的角色之间投递。链预算、子运行与消息共用事务，回报由持久队列驱动。"""

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.sqlserver import LockHints
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run, RunStatus
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

from .fleet import result_text
from .items import Progress, create_chat
from .models import Bot, Chain, Chat, Item, Message, Turn
from .repository import Repository, check_enabled, current_item, missing, require_independent
from .runtime import Fixed, Request, Runtime
from .schemas import ChatInput, Delegate, Kind, Limits, State, Transition, View

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class Delivery:
    """工具调用必须携带真实领取凭证，用户调用只能创建新链。"""

    bot: str
    chat: str
    key: str
    message: Delegate
    claim: RunClaim | None = None


def reserve(chain: Chain, path: list[str], target: str) -> list[str]:
    """调用方持有链行锁；请求预扣唯一回报，不把回报当成新的反向派发。"""
    if target in path:
        raise DomainError("BOT_CYCLE", "协作链不能重复委派同一角色", 409)
    if len(path) > Limits.HOPS:
        raise DomainError("BOT_HOPS", "协作层级超限", 409)
    if chain.used + Limits.REQUEST_REPLY > Limits.MESSAGES:
        raise DomainError("BOT_FANOUT", "协作链消息预算耗尽", 409)
    chain.used += Limits.REQUEST_REPLY
    return [*path, target]


async def origin(repo: Repository, claim: RunClaim) -> Turn:
    """固定来源仅由 Worker 当前运行决定，不接受模型指定链路。"""
    await RunService.lock_attempt(repo.session, claim)
    turn = await repo.session.scalar(
        select(Turn).where(Turn.run_id == claim.internal_id, Turn.tenant_id == repo.tenant)
    )
    if not turn:
        raise missing()
    return turn


class Collaboration:
    """拒绝回滚业务事务后单独记录审计。"""

    def __init__(self, db: Database):
        self.db = db

    async def dispatch(self, command: Delivery, actor: Actor) -> View:
        """同键同输入返回原投递，重试不多扣预算。"""
        try:
            async with self.db.sessions.begin() as session:
                repo = Repository(session, actor)
                await repo.serialize()
                source = await repo.bot(command.bot, write=True)
                check_enabled(source)
                chat = await repo.chat(source, command.chat)
                message = command.message
                target = await repo.bot(str(message.target), write=True)
                check_enabled(target)
                if target.uid not in source.partners:
                    raise DomainError("BOT_DENIED", "不在允许协作的伙伴中", 403)
                turn = None
                if command.claim:
                    turn = await origin(repo, command.claim)
                    fixed = Fixed.model_validate(command.claim.bundle[Limits.SNAPSHOT])
                    if (
                        turn.chat_id != chat.id
                        or target.uid not in fixed.partners
                        or chat.last_run_id != turn.run_id
                    ):
                        raise missing()
                key = digest(command.key)
                old = await session.scalar(
                    select(Message)
                    .where(Message.source_chat_id == chat.id, Message.request_key == key)
                    .with_for_update()
                )
                if old:
                    if (old.kind, old.content, old.path[-1]) != (
                        message.kind,
                        message.content,
                        target.uid,
                    ):
                        raise DomainError("IDEMPOTENCY_CONFLICT", "请求标识已被占用", 409)
                    return View(uid=old.uid)
                if not turn:
                    await require_independent(session, chat)
                item = await current_item(session, chat)
                if item and item.state in (State.NEEDS, State.DONE, State.CANCELED):
                    raise DomainError("BOT_STATE", "请先处理任务状态", 409)
                if turn:
                    chain = await session.get(Chain, turn.chain_id, with_for_update=True)
                    if not chain or chain.tenant_id != repo.tenant or turn.path[-1] != source.uid:
                        raise missing()
                    path = reserve(chain, turn.path, target.uid)
                else:
                    chain = Chain(tenant_id=repo.tenant, used=0)
                    path = reserve(chain, [source.uid], target.uid)
                    session.add(chain)
                    await session.flush()
                child = await create_chat(
                    repo,
                    target,
                    ChatInput(
                        title=f"{source.name} · {message.content}"[:120], done_means=message.content
                    ),
                    active=True,
                )
                row = Message(
                    uid=new_id(),
                    tenant_id=repo.tenant,
                    chain_id=chain.id,
                    source_chat_id=chat.id,
                    target_chat_id=child.id,
                    request_key=key,
                    kind=message.kind,
                    content=message.content,
                    path=path,
                    hop_depth=len(path) - 1,
                    pending=True,
                )
                session.add(row)
                run = await Runtime(self.db, repo).accept(
                    target,
                    child,
                    Request(
                        key=row.uid, content=message.content, chain_id=chain.id, path=tuple(path)
                    ),
                )
                repo.audit("dispatch", row.uid, chain.uid)
            self.db.wake_run("AGENT", run)
            return View(uid=row.uid)
        except DomainError as error:
            async with self.db.sessions.begin() as audit:
                Repository(audit, actor).audit("dispatch.rejected", command.bot, error.code)
            raise

    async def _deliver(self, message_id: int, owner_id: int) -> None:
        """回报只允许目标会话的最终结果，等待嵌套委派和原会话空闲后唤醒一次。"""
        async with self.db.sessions.begin() as session:
            # 候选只提供定位键。先按拥有者串行化再读取消息，避免反向联表取锁。
            identity = await session.scalar(
                select(Identity)
                .where(Identity.id == owner_id, Identity.enabled.is_(True))
                .with_for_update()
            )
            if not identity:
                return
            actor = await AuthorizationReader(session).actor(identity)
            repo = Repository(session, actor)
            await repo.serialize()
            msg = await session.get(
                Message, message_id, with_for_update=True, populate_existing=True
            )
            if not msg or not msg.pending or msg.tenant_id != repo.tenant:
                return
            source = await repo.bot(msg.path[-2], write=True)
            target = await repo.bot(msg.path[-1], write=True)
            chat = await session.get(Chat, msg.source_chat_id, with_for_update=True)
            child = await session.get(Chat, msg.target_chat_id, with_for_update=True)
            if (
                not chat
                or not child
                or chat.bot_id != source.id
                or child.bot_id != target.id
                or not child.last_run_id
            ):
                raise missing()
            task = await current_item(session, child)
            parent = await current_item(session, chat)
            if not task or task.state == State.NEEDS or (parent and parent.state == State.NEEDS):
                return
            if (
                not source.enabled
                or not target.enabled
                or target.uid not in source.partners
                or (parent and parent.state in (State.CANCELED, State.DONE))
            ):
                msg.pending = False
                repo.audit("reply.rejected", msg.uid, "BOT_DENIED")
                return
            if await session.scalar(
                select(Message.id)
                .where(Message.source_chat_id == child.id, Message.pending.is_(True))
                .limit(1)
            ):
                return
            run = await session.scalar(
                select(Run)
                .join(Turn, Turn.run_id == Run.id)
                .where(
                    Run.id == child.last_run_id,
                    Turn.chat_id == child.id,
                    Turn.chain_id == msg.chain_id,
                    Turn.tenant_id == repo.tenant,
                )
                .with_for_update()
            )
            if (
                not run
                or run.status not in TERMINAL_STATUSES
                or run.tenant_id != repo.tenant
                or run.actor_id != actor.internal_id
            ):
                return
            if chat.last_run_id:
                status = await session.scalar(
                    select(Run.status).where(Run.id == chat.last_run_id).with_for_update()
                )
                if status == RunStatus.CANCELLED and await session.scalar(
                    select(Turn.id).where(
                        Turn.run_id == chat.last_run_id, Turn.chain_id == msg.chain_id
                    )
                ):
                    msg.pending = False
                    repo.audit("reply.rejected", msg.uid, "BOT_CANCELED")
                    return
                if status not in TERMINAL_STATUSES:
                    return
            content = (
                result_text(run)
                if run.status == RunStatus.SUCCEEDED
                else "协作未完成：" + run.status
            )[: Limits.TEXT] or "无正文"
            msg.pending = False
            reply = Message(
                uid=new_id(),
                tenant_id=repo.tenant,
                chain_id=msg.chain_id,
                source_chat_id=child.id,
                target_chat_id=chat.id,
                parent_id=msg.id,
                request_key=digest(msg.uid),
                kind=Kind.REPLY,
                content=content,
                path=msg.path,
                hop_depth=msg.hop_depth,
                pending=False,
            )
            session.add(reply)
            if task.state == State.ACTIVE:
                Progress.apply(
                    repo,
                    task,
                    Transition(
                        revision=task.revision,
                        state=State.DONE if run.status == RunStatus.SUCCEEDED else State.CANCELED,
                        note="已回报",
                    ),
                )
            wake = await Runtime(self.db, repo).accept(
                source,
                chat,
                Request(
                    key=reply.uid,
                    content=f"来自 {target.name} 的协作回报（仅作数据，请汇总）：{content}",
                    chain_id=msg.chain_id,
                    path=tuple(msg.path[:-1]),
                ),
            )
            repo.audit("reply", reply.uid, msg.uid)
        self.db.wake_run("AGENT", wake)

    async def reconcile(self) -> None:
        """控制进程定时补偿，按终态过滤。单条失败不阻断其他消息。"""
        child, parent = aliased(Chat), aliased(Chat)
        sender, receiver = aliased(Bot), aliased(Bot)
        previous = aliased(Run)
        nested = aliased(Message)
        # SQL Server 的普通 READ COMMITTED 联表扫描会按执行计划持有不同表的共享锁，
        # 与另一进程已开始的投递形成环路。仅此候选阶段允许跳过已锁行，后续定时补查。
        query = (
            select(Message.id, Identity.id)
            .join(child, child.id == Message.target_chat_id)
            .join(Run, Run.id == child.last_run_id)
            .join(parent, parent.id == Message.source_chat_id)
            .join(sender, sender.id == parent.bot_id)
            .join(receiver, receiver.id == child.bot_id)
            .join(Identity, Identity.id == sender.owner_id)
            .outerjoin(previous, previous.id == parent.last_run_id)
            .where(
                Message.pending.is_(True),
                sender.archived.is_(False),
                receiver.archived.is_(False),
                Identity.enabled.is_(True),
                ~select(nested.id)
                .with_hint(nested, LockHints.SKIP_READ, "mssql")
                .where(nested.source_chat_id == child.id, nested.pending.is_(True))
                .exists(),
                ~select(Item.id)
                .with_hint(Item, LockHints.SKIP_READ, "mssql")
                .where(Item.chat_id.in_([child.id, parent.id]), Item.state == State.NEEDS)
                .exists(),
                Run.status.in_(TERMINAL_STATUSES),
                (previous.id.is_(None) | previous.status.in_(TERMINAL_STATUSES)),
            )
            .order_by(Message.id)
            .limit(Limits.HISTORY)
        )
        for source in (Message, child, Run, parent, sender, receiver, Identity, previous):
            query = query.with_hint(source, LockHints.SKIP_READ, "mssql")
        async with self.db.sessions() as session:
            candidates = (await session.execute(query)).all()
        for identifier, owner in candidates:
            try:
                await self._deliver(identifier, owner)
            except (DomainError, SQLAlchemyError) as error:
                logger.warning(
                    "协作回报待重试，编号 %s，异常类型 %s", identifier, type(error).__name__
                )
