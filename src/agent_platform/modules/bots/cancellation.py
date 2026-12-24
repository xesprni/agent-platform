"""托管运行取消。先预读下游，再按角色、会话、任务、线程、引擎、运行全序复核。"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentProfile, AgentThread
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

from .items import Progress
from .models import Chat, Item, Message, Turn
from .repository import Repository, current_item, lock_roles, missing
from .schemas import Limits, State, Transition


@dataclass(frozen=True)
class Root:
    """可信定位和用户所见修订，两入口只能指定其中一类。"""

    chat: int
    run: int | None = None
    item: str | None = None
    change: Transition | None = None


class Cancellation:
    """只有发起人可终止自己的个人链，不依赖已撤销的 Profile 可读性。"""

    def __init__(self, db: Database, actor: Actor, runs: RunService):
        self.db, self.actor, self.runs = db, actor, runs

    async def run(self, uid: str) -> JsonObject | None:
        """未托管的运行返回空，交由原 Agent 授权路径处理。"""
        async with self.db.sessions() as session:
            pair = (
                await session.execute(
                    select(Turn.chat_id, Turn.run_id)
                    .join(Run, Run.id == Turn.run_id)
                    .where(
                        Run.uid == parse_public_uid(uid),
                        Run.tenant_id == self.actor.tenant_id,
                        Run.actor_id == self.actor.internal_id,
                    )
                )
            ).one_or_none()
        if not pair:
            return None
        status = await self._cancel(Root(chat=pair[0], run=pair[1]))
        return {"id": uid, "run_id": uid, "status": status}

    async def item(self, bot_uid: str, uid: str, command: Transition) -> None:
        """手工计划可无运行，已执行任务只能取消当前绑定的运行。"""
        self.actor.require(Permission.EDIT)
        async with self.db.sessions() as session:
            bot = await Repository(session, self.actor).bot(bot_uid)
            identifier = await session.scalar(
                select(Item.chat_id).where(
                    Item.uid == parse_public_uid(uid),
                    Item.tenant_id == self.actor.tenant_id,
                    Item.bot_id == bot.id,
                )
            )
        if identifier is None:
            raise missing()
        await self._cancel(Root(chat=identifier, item=parse_public_uid(uid), change=command))

    async def _tree(self, session: AsyncSession, root: int) -> tuple[set[int], set[int]]:
        chats, frontier = {root}, {root}
        for _ in range(Limits.HOPS):
            frontier = set(
                await session.scalars(
                    select(Message.target_chat_id).where(
                        Message.tenant_id == self.actor.tenant_id,
                        Message.source_chat_id.in_(frontier),
                        Message.pending.is_(True),
                    )
                )
            )
            if not frontier:
                break
            chats.update(frontier)
        roles = set(
            await session.scalars(
                select(Chat.bot_id).where(
                    Chat.id.in_(chats),
                    Chat.tenant_id == self.actor.tenant_id,
                    Chat.application_id.is_(None),
                )
            )
        )
        return chats, roles

    async def _cancel(self, root: Root) -> str | None:
        # 独立预读，避免 MySQL 一致性视图让锁后复核沿用锁前快照。
        async with self.db.sessions() as session:
            tree = await self._tree(session, root.chat)
        identifiers, roles = tree
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            locked = await lock_roles(session, repo.tenant, roles, self.actor.internal_id)
            if not roles or len(locked) != len(roles):
                raise missing()
            if tree != await self._tree(session, root.chat):
                raise DomainError("BOT_CONFLICT", "委派关系已变化，请重试", 409)
            chats = []
            for identifier in sorted(identifiers):
                chat = await session.get(Chat, identifier, with_for_update=True)
                if (
                    not chat
                    or chat.bot_id not in roles
                    or chat.application_id
                    or chat.tenant_id != repo.tenant
                ):
                    raise missing()
                if chat.id == root.chat and root.run and root.run != chat.last_run_id:
                    raise DomainError("BOT_CONFLICT", "运行已变化", 409)
                chats.append(chat)
            for chat in chats:
                item = await current_item(session, chat)
                if item and item.run_id != chat.last_run_id:
                    raise missing()
                if chat.id == root.chat and root.change:
                    if not item or item.uid != root.item:
                        raise DomainError("BOT_CONFLICT", "任务已变化", 409)
                    Progress.apply(repo, item, root.change)
                elif item and item.state not in (State.DONE, State.CANCELED):
                    Progress.apply(
                        repo,
                        item,
                        Transition(revision=item.revision, state=State.CANCELED, note="运行已取消"),
                    )
            pending = await session.scalars(
                select(Message)
                .where(
                    Message.tenant_id == repo.tenant,
                    Message.source_chat_id.in_(identifiers),
                    Message.pending.is_(True),
                )
                .order_by(Message.id)
                .with_for_update()
            )
            for message in pending:
                message.pending = False
                repo.audit("reply.rejected", message.uid, "BOT_CANCELED")
            threads = {}
            for key in sorted({c.thread_id for c in chats if c.thread_id}):
                thread = await session.get(AgentThread, key, with_for_update=True)
                if (
                    not thread
                    or thread.tenant_id != repo.tenant
                    or thread.actor_id != self.actor.internal_id
                ):
                    raise missing()
                threads[key] = thread
            for key in sorted({t.profile_id for t in threads.values()}):
                await session.get(AgentProfile, key, with_for_update=True)
            status = None
            for chat in sorted(chats, key=lambda c: c.last_run_id or 0):
                if not chat.last_run_id:
                    continue
                run = await session.get(Run, chat.last_run_id, with_for_update=True)
                if not run or not chat.thread_id:
                    raise missing()
                stopped = await self.runs.cancel(
                    run.uid, self.actor, transaction=session, managed_chat_id=chat.id
                )
                if chat.id == root.chat:
                    status = stopped.status
                await ConversationService._release_terminal_locked(session, threads[chat.thread_id])
            return status
