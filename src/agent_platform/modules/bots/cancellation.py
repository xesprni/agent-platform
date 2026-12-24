"""托管运行取消。先预读下游，再按角色、会话、任务、线程、引擎、运行全序复核。"""

from dataclasses import dataclass
from itertools import batched
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentProfile, AgentThread
from agent_platform.modules.applications.models import Application
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import JsonObject

from .items import Progress
from .models import Chat, Item, Message, Turn
from .repository import Repository, check_revision, current_item, lock_roles, missing
from .schemas import Limits, State, Transition


@dataclass(frozen=True)
class Root:
    """可信定位和用户所见修订，两入口只能指定其中一类。"""

    chat: int
    run: int | None = None
    item: str | None = None
    change: Transition | None = None


@dataclass(frozen=True)
class Archive:
    """仅归档入口允许同一角色拥有多个取消根。"""

    bot: int
    uid: str
    revision: int


@dataclass(frozen=True)
class Branch:
    """预读只确定锁集合。锁定所有角色后重新发现，集合变化则拒绝提交。"""

    chats: set[int]
    roles: set[int]
    messages: set[int]


class Cancellation:
    """只有发起人可终止自己的个人链，不依赖已撤销的 Profile 可读性。"""

    # 即使小表统计信息偏向 pending 扫描，SQL Server 也只能按会话键查找，
    # 避免共享读锁等待无关租户的在途消息。不能跳读，否则归档可能漏掉子链。
    OUTGOING: Final = "WITH (FORCESEEK (uq_bot_a2a_message_source_chat_id (source_chat_id)))"
    INCOMING: Final = "WITH (FORCESEEK (ix_bot_a2a_message_target_chat_id (target_chat_id)))"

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
        status = await self._cancel(Root(chat=pair[0], run=pair[1]), include_archived=True)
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

    async def archive(self, uid: str, revision: int) -> None:
        """先定位，不能先锁发起方再发现主键较小的下游角色。"""
        self.actor.require(Permission.EDIT)
        async with self.db.sessions() as session:
            bot = await Repository(session, self.actor).bot(uid)
            root = Archive(bot.id, bot.uid, revision)
        await self._cancel(root)

    async def _active_chats(self, session: AsyncSession, bot_id: int) -> set[int]:
        """分别按角色、任务和消息来源定位。只读标识，不在联表扫描上加排他锁。"""
        tenant = self.actor.tenant_id
        own = select(Chat.id).where(Chat.bot_id == bot_id, Chat.tenant_id == tenant)
        active = set(
            await session.scalars(
                own.join(Run, Run.id == Chat.last_run_id).where(
                    Run.tenant_id == tenant, Run.status.not_in(TERMINAL_STATUSES)
                )
            )
        )
        active.update(
            await session.scalars(
                select(Item.chat_id).where(
                    Item.tenant_id == tenant,
                    Item.bot_id == bot_id,
                    Item.state.not_in((State.DONE, State.CANCELED)),
                )
            )
        )
        active.update(
            await session.scalars(
                select(Message.source_chat_id)
                .with_hint(Message, self.OUTGOING, "mssql")
                .where(
                    Message.tenant_id == tenant,
                    Message.source_chat_id.in_(own),
                    Message.pending.is_(True),
                )
            )
        )
        return active

    async def _tree(self, session: AsyncSession, root: Root | Archive) -> Branch:
        tenant = self.actor.tenant_id
        roles: set[int] = set()
        messages: set[int] = set()
        if isinstance(root, Archive):
            roles.add(root.bot)
            chats = await self._active_chats(session, root.bot)
            # 归档被委派方要收口入向消息，但不能反向取消上游或它的其他任务。
            own = select(Chat.id).where(Chat.bot_id == root.bot, Chat.tenant_id == tenant)
            messages.update(
                await session.scalars(
                    select(Message.id)
                    .with_hint(Message, self.INCOMING, "mssql")
                    .where(
                        Message.tenant_id == tenant,
                        Message.target_chat_id.in_(own),
                        Message.pending.is_(True),
                    )
                )
            )
        else:
            chats = {root.chat}
        frontier = chats.copy()
        for _ in range(Limits.HOPS + 1):
            children: set[int] = set()
            for batch in batched(frontier, Limits.PAGE):
                edges = await session.execute(
                    select(Message.id, Message.target_chat_id)
                    .with_hint(Message, self.OUTGOING, "mssql")
                    .where(
                        Message.tenant_id == tenant,
                        Message.source_chat_id.in_(batch),
                        Message.pending.is_(True),
                    )
                )
                for edge, target in edges:
                    messages.add(edge)
                    children.add(target)
            frontier = children - chats
            if not frontier:
                break
            chats.update(frontier)
        else:
            raise DomainError("BOT_CONFLICT", "委派层级异常，请检查任务", 409)
        for batch in batched(chats, Limits.PAGE):
            roles.update(
                await session.scalars(
                    select(Chat.bot_id).where(Chat.id.in_(batch), Chat.tenant_id == tenant)
                )
            )
        return Branch(chats, roles, messages)

    async def _cancel(self, root: Root | Archive, *, include_archived: bool = False) -> str | None:
        # 独立预读，避免 MySQL 一致性视图让锁后复核沿用锁前快照。
        async with self.db.sessions() as session:
            tree = await self._tree(session, root)
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            locked = await lock_roles(
                session,
                repo.tenant,
                tree.roles,
                self.actor.internal_id,
                include_archived=include_archived,
            )
            if not tree.roles or len(locked) != len(tree.roles):
                raise missing()
            archive = locked.get(root.uid) if isinstance(root, Archive) else None
            if isinstance(root, Archive):
                if not archive or archive.id != root.bot:
                    raise missing()
                check_revision(archive.revision, root.revision)
                if archive.external:
                    self.actor.require(Permission.APPLICATIONS_MANAGE)
            if tree != await self._tree(session, root):
                raise DomainError("BOT_CONFLICT", "委派关系已变化，请重试", 409)
            chats = await self._lock_chats(repo, root, tree)
            # 两端写操作均先锁角色。逐主键复核，避免跨租户扫描时持有 XLOCK。
            for identifier in sorted(tree.messages):
                message = await session.get(
                    Message, identifier, with_for_update=True, populate_existing=True
                )
                if not message or message.tenant_id != repo.tenant:
                    raise missing()
                if message.pending:
                    message.pending = False
                    repo.audit(
                        "reply.rejected", message.uid, "BOT_ARCHIVED" if archive else "BOT_CANCELED"
                    )
            status = await self._stop_runs(repo, root, chats)
            if archive:
                archive.archived = True
                archive.enabled = False
                archive.revision += 1
                repo.audit("archive", archive.uid)
            return status

    async def _lock_chats(self, repo: Repository, root: Root | Archive, tree: Branch) -> list[Chat]:
        chats = []
        for identifier in sorted(tree.chats):
            chat = await repo.session.get(Chat, identifier, with_for_update=True)
            if not chat or chat.bot_id not in tree.roles or chat.tenant_id != repo.tenant:
                raise missing()
            if chat.application_id is not None:
                if not isinstance(root, Archive) or root.bot != chat.bot_id:
                    raise missing()
                self.actor.require(Permission.APPLICATIONS_MANAGE)
            if (
                isinstance(root, Root)
                and chat.id == root.chat
                and root.run
                and root.run != chat.last_run_id
            ):
                raise DomainError("BOT_CONFLICT", "运行已变化", 409)
            chats.append(chat)
        for chat in chats:
            item = await current_item(repo.session, chat)
            if item and item.run_id != chat.last_run_id:
                raise missing()
            if isinstance(root, Root) and chat.id == root.chat and root.change:
                if not item or item.uid != root.item:
                    raise DomainError("BOT_CONFLICT", "任务已变化", 409)
                Progress.apply(repo, item, root.change)
            elif item and item.state not in (State.DONE, State.CANCELED):
                Progress.apply(
                    repo,
                    item,
                    Transition(revision=item.revision, state=State.CANCELED, note="运行已取消"),
                )
        return chats

    async def _stop_runs(
        self, repo: Repository, root: Root | Archive, chats: list[Chat]
    ) -> str | None:
        """归档只允许管理本角色的应用任务，线程和运行须同时属于该应用的专用身份。"""
        session = repo.session
        actors: dict[int, int] = {}
        for batch in batched({c.application_id for c in chats if c.application_id}, Limits.PAGE):
            for app, identity in await session.execute(
                select(Application.id, Application.service_identity_id).where(
                    Application.tenant_id == repo.tenant, Application.id.in_(batch)
                )
            ):
                actors[app] = identity
        threads = {}
        for key in sorted({c.thread_id for c in chats if c.thread_id}):
            thread = await session.get(AgentThread, key, with_for_update=True)
            if not thread or thread.tenant_id != repo.tenant:
                raise missing()
            threads[key] = thread
        for key in sorted({t.profile_id for t in threads.values()}):
            await session.get(AgentProfile, key, with_for_update=True)
        status = None
        for chat in sorted(chats, key=lambda c: c.last_run_id or 0):
            if not chat.last_run_id:
                continue
            expected = (
                actors.get(chat.application_id) if chat.application_id else self.actor.internal_id
            )
            if not chat.thread_id or threads[chat.thread_id].actor_id != expected:
                raise missing()
            run = await session.get(Run, chat.last_run_id, with_for_update=True)
            if not run or run.tenant_id != repo.tenant or run.actor_id != expected:
                raise missing()
            if run.status not in TERMINAL_STATUSES:
                await self.runs.cancel(
                    run.uid,
                    self.actor,
                    transaction=session,
                    managed_chat_id=chat.id,
                    managed_application_id=chat.application_id,
                )
            if isinstance(root, Root) and chat.id == root.chat:
                self.actor.require(Permission.EXECUTE)
                status = run.status
            await ConversationService._release_terminal_locked(session, threads[chat.thread_id])
        return status
