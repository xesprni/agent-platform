"""角色、记忆和工作台查询。目录使用有界批量投影，避免循环查询。"""

from collections import defaultdict

from sqlalchemy import case, func, or_, select, union_all
from sqlalchemy.orm import aliased, load_only

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import (
    AgentProfile,
    AgentProfileRevision,
    AgentRun,
    AgentThread,
)
from agent_platform.modules.agents.profile_access import AgentProfileAccess
from agent_platform.modules.applications.models import Application
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import Run
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json

from .models import Bot, Chain, Chat, Item, ItemEvent, Memory, Message, Remote, Turn
from .repository import Repository, check_revision, missing
from .schemas import (
    AgentChoice,
    BotInput,
    ChatView,
    History,
    ItemView,
    Limits,
    MemoryInput,
    MemoryView,
    MessageView,
    Named,
    ProfileView,
    State,
    Team,
    TurnView,
    View,
    Workspace,
)


def result_text(run: Run) -> str:
    """只取最终答复，不向接入方返回运行快照、工具或异常详情。"""
    result = run.result or {}
    content = result.get("content")
    if isinstance(content, str):
        return content
    return canonical_json(result["output"]) if "output" in result else ""


class Fleet:
    """个人角色设置与读模型。"""

    def __init__(self, database: Database, actor: Actor):
        self.db = database
        self.actor = actor
        self.tenant = actor.tenant_id

    async def team(self) -> Team:
        """聚合待确认数，不读取外部应用的对话。"""
        actor = self.actor
        actor.require(Permission.READ)
        async with self.db.sessions() as session:
            counts = (
                select(func.count(Item.id))
                .where(
                    Item.bot_id == Bot.id, Item.tenant_id == self.tenant, Item.state == State.NEEDS
                )
                .scalar_subquery()
            )
            rows = await session.execute(
                select(
                    Bot,
                    case(
                        (AgentProfileAccess.visible_condition(actor), AgentProfile.uid), else_=None
                    ),
                    counts,
                )
                .join(AgentProfile, AgentProfile.id == Bot.profile_id)
                .where(
                    Bot.tenant_id == self.tenant,
                    Bot.owner_id == actor.internal_id,
                    Bot.archived.is_(False),
                )
                .order_by(Bot.id.desc())
                .limit(Limits.PAGE + 1)
            )
            bots = [
                ProfileView.model_validate(
                    {
                        **vars_public(bot),
                        "agent_uid": uid or "00000000-0000-0000-0000-000000000000",
                        "restricted": uid is None,
                        "needs": count,
                    }
                )
                for bot, uid, count in rows
            ]
            choices = await session.execute(
                select(AgentProfile.uid, AgentProfile.name, AgentProfileRevision.revision)
                .join(AgentProfileRevision, AgentProfileRevision.profile_id == AgentProfile.id)
                .where(
                    AgentProfileAccess.visible_condition(actor),
                    AgentProfile.enabled.is_(True),
                    AgentProfile.deleted_at.is_(None),
                    AgentProfileRevision.published.is_(True),
                )
                .order_by(AgentProfile.id.desc(), AgentProfileRevision.revision.desc())
                .limit(Limits.PAGE + 1)
            )
            apps = []
            if actor.is_admin:
                apps = [
                    Named(uid=uid, name=name)
                    for uid, name in await session.execute(
                        select(Application.uid, Application.name)
                        .where(Application.tenant_id == self.tenant, Application.enabled.is_(True))
                        .order_by(Application.id.desc())
                        .limit(Limits.PAGE + 1)
                    )
                ]
            versions = choices.all()
            return Team(
                bots=bots[: Limits.PAGE],
                bots_truncated=len(bots) > Limits.PAGE,
                applications=apps[: Limits.PAGE],
                applications_truncated=len(apps) > Limits.PAGE,
                agents_truncated=len(versions) > Limits.PAGE,
                admin=actor.is_admin,
                agents=[
                    AgentChoice(uid=uid, name=name, revision=revision)
                    for uid, name, revision in versions[: Limits.PAGE]
                ],
            )

    async def save(self, command: BotInput, uid: str | None = None) -> View:
        """发布修订、伙伴和应用名单与设置一起核验。"""
        self.actor.require(Permission.EDIT)
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            partners = [str(item) for item in command.partners]
            apps = [str(item) for item in command.applications] if command.external else []
            key = parse_public_uid(uid) if uid else new_id()
            if not key:
                raise missing()
            locked = await repo.roles(set(partners) | ({key} if uid else set()))
            if uid and key not in locked:
                raise missing()
            bot = (
                locked[key]
                if uid
                else Bot(
                    tenant_id=self.tenant, owner_id=self.actor.internal_id, uid=key, revision=0
                )
            )
            if key in partners or not set(partners) <= locked.keys():
                raise DomainError("BOT_PARTNER_INVALID", "协作伙伴已失效，请移除后保存", 422)
            if command.external or (uid and bot.external):
                self.actor.require(Permission.APPLICATIONS_MANAGE)
                found = set()
                ids = await session.scalars(
                    select(Application.id).where(
                        Application.tenant_id == self.tenant, Application.uid.in_(apps)
                    )
                )
                for identifier in sorted(ids):
                    app = await session.get(
                        Application, identifier, with_for_update=True, populate_existing=True
                    )
                    if app and app.enabled and app.tenant_id == self.tenant:
                        found.add(app.uid)
                if found != set(apps):
                    raise DomainError("BOT_APP_INVALID", "接入应用已失效，请移除后保存", 422)
            check_revision(bot.revision, command.revision)
            candidate = await AgentProfileAccess.require(
                session, str(command.agent_uid), self.actor, execution=True
            )
            profile = await AgentProfileAccess.require_by_id(
                session, candidate.id, self.actor, execution=True, lock=True
            )
            published = await session.scalar(
                select(AgentProfileRevision.published).where(
                    AgentProfileRevision.profile_id == profile.id,
                    AgentProfileRevision.revision == command.agent_revision,
                )
            )
            if not published:
                raise DomainError("BOT_UNPUBLISHED", "请选择已发布的 Agent 修订", 409)
            if command.external and (profile.visibility != "tenant" or not apps):
                raise DomainError("BOT_GRANT", "请绑定租户共享 Agent 并选择接入应用", 422)
            bot.profile_id = profile.id
            bot.agent_revision = command.agent_revision
            bot.name, bot.description, bot.soul_prompt = (
                command.name,
                command.description,
                command.soul_prompt,
            )
            bot.avatar, bot.color = command.avatar, command.color
            bot.partners, bot.external, bot.applications = partners, command.external, apps
            bot.enabled = command.enabled
            bot.revision += 1
            if not uid:
                session.add(bot)
                await session.flush()
                session.add(
                    Chat(
                        bot_id=bot.id,
                        tenant_id=self.tenant,
                        title="主页对话",
                        scope_key=Limits.HOME,
                    )
                )
            repo.audit("save", bot.uid, str(bot.revision))
            return View(uid=bot.uid)

    async def archive(self, uid: str, revision: int) -> None:
        """角色归档保留运行证据。"""
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            bot = await repo.bot(uid, write=True)
            check_revision(bot.revision, revision)
            if bot.external:
                self.actor.require(Permission.APPLICATIONS_MANAGE)
            # 涉及该角色的派发和回报都先锁它。仅收口消息，不反锁对端角色。
            chats = select(Chat.id).where(Chat.bot_id == bot.id, Chat.tenant_id == repo.tenant)
            while True:
                messages = list(
                    await session.scalars(
                        select(Message)
                        .where(
                            Message.tenant_id == repo.tenant,
                            Message.pending.is_(True),
                            or_(
                                Message.source_chat_id.in_(chats), Message.target_chat_id.in_(chats)
                            ),
                        )
                        .order_by(Message.id)
                        .limit(Limits.PAGE)
                        .with_for_update()
                    )
                )
                if not messages:
                    break
                for message in messages:
                    message.pending = False
                    repo.audit("reply.rejected", message.uid, "BOT_ARCHIVED")
                await session.flush()
            bot.archived = True
            bot.enabled = False
            bot.revision += 1
            repo.audit("archive", bot.uid)

    async def memory(self, uid: str, command: MemoryInput, record: str | None = None) -> View:
        """记忆与角色绑定，更新必须匹配原修订。"""
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            bot = await repo.bot(uid, write=True)
            row = Memory(tenant_id=self.tenant, bot_id=bot.id, revision=0, uid=new_id())
            if record:
                existing = await session.scalar(
                    select(Memory)
                    .where(
                        Memory.uid == parse_public_uid(record),
                        Memory.bot_id == bot.id,
                        Memory.tenant_id == self.tenant,
                    )
                    .with_for_update()
                )
                if existing is None:
                    raise missing()
                row = existing
            elif (
                await session.scalar(
                    select(func.count(Memory.id)).where(
                        Memory.bot_id == bot.id, Memory.tenant_id == self.tenant
                    )
                )
                or 0
            ) >= Limits.PAGE:
                raise DomainError(
                    "BOT_MEMORY_LIMIT", "每个助手最多保留 100 条记忆，请先遗忘旧记录", 409
                )
            check_revision(row.revision, command.revision)
            row.topic, row.source, row.active, row.content = (
                command.topic,
                command.source,
                command.active,
                command.content,
            )
            row.revision += 1
            session.add(row)
            repo.audit("memory.save", row.uid)
            return View(uid=row.uid)

    async def forget(self, uid: str, record: str, revision: int) -> None:
        """遗忘只影响未来的接受，已提交快照不可改写。"""
        async with self.db.sessions.begin() as session:
            bot = await Repository(session, self.actor).bot(uid, write=True)
            row = await session.scalar(
                select(Memory)
                .where(
                    Memory.uid == parse_public_uid(record),
                    Memory.bot_id == bot.id,
                    Memory.tenant_id == self.tenant,
                )
                .with_for_update()
            )
            if row is None:
                raise missing()
            check_revision(row.revision, revision)
            await session.delete(row)
            Repository(session, self.actor).audit("memory.delete", row.uid)

    async def workspace(self, uid: str) -> Workspace:
        """活动任务优先，时间线和会话均按页限量。"""
        async with self.db.sessions() as session:
            bot = await Repository(session, self.actor).bot(uid)
            rows = await session.execute(
                select(Chat, AgentThread.uid)
                .outerjoin(AgentThread, Chat.thread_id == AgentThread.id)
                .where(
                    Chat.bot_id == bot.id,
                    Chat.tenant_id == self.tenant,
                    Chat.application_id.is_(None),
                )
                .order_by(case((Chat.scope_key == Limits.HOME, 0), else_=1), Chat.id.desc())
                .limit(Limits.PAGE + 1)
            )
            chats = [
                ChatView(uid=c.uid, home=c.scope_key == Limits.HOME, title=c.title, thread_uid=t)
                for c, t in rows
            ]
            memories = await session.scalars(
                select(Memory)
                .where(Memory.bot_id == bot.id, Memory.tenant_id == self.tenant)
                .order_by(Memory.id.desc())
                .limit(Limits.PAGE + 1)
            )
            remotes = await session.scalars(
                select(Remote)
                .options(load_only(Remote.uid, Remote.name))
                .where(
                    Remote.bot_id == bot.id,
                    Remote.tenant_id == self.tenant,
                    Remote.enabled.is_(True),
                )
                .order_by(Remote.id.desc())
                .limit(Limits.PAGE + 1)
            )
            tasks = (
                await session.execute(
                    select(Item, Chat.uid)
                    .join(Chat, Chat.id == Item.chat_id)
                    .where(
                        Item.bot_id == bot.id,
                        Item.tenant_id == self.tenant,
                        Chat.application_id.is_(None),
                    )
                    .order_by(case((Item.state == State.NEEDS, 0), else_=1), Item.id.desc())
                    .limit(Limits.PAGE + 1)
                )
            ).all()
            notes: dict[int, list[str]] = defaultdict(list)
            truncated = len(tasks) > Limits.PAGE
            tasks = tasks[: Limits.PAGE]
            if tasks:
                ranked = (
                    select(
                        ItemEvent.item_id,
                        ItemEvent.note,
                        func.row_number()
                        .over(partition_by=ItemEvent.item_id, order_by=ItemEvent.id.desc())
                        .label("position"),
                    )
                    .where(
                        ItemEvent.item_id.in_([item.id for item, _ in tasks]),
                        ItemEvent.tenant_id == self.tenant,
                    )
                    .subquery()
                )
                for key, note in await session.execute(
                    select(ranked.c.item_id, ranked.c.note)
                    .where(ranked.c.position <= Limits.EVENTS + 1)
                    .order_by(ranked.c.position)
                ):
                    notes[key].append(note)
            facts = memories.all()
            endpoints = remotes.all()
            return Workspace(
                chats=chats[: Limits.PAGE],
                chats_truncated=len(chats) > Limits.PAGE,
                items_truncated=truncated,
                memories_truncated=len(facts) > Limits.PAGE,
                remotes_truncated=len(endpoints) > Limits.PAGE,
                memories=[
                    MemoryView.model_validate(record, from_attributes=True)
                    for record in facts[: Limits.PAGE]
                ],
                remotes=[Named.model_validate(row) for row in endpoints[: Limits.PAGE]],
                items=[
                    ItemView(
                        uid=item.uid,
                        chat_uid=chat,
                        title=item.title,
                        state=State(item.state),
                        revision=item.revision,
                        done_means=item.done_means,
                        context=item.context,
                        question=item.question,
                        choices=item.choices,
                        events=notes[item.id][: Limits.EVENTS],
                        events_truncated=len(notes[item.id]) > Limits.EVENTS,
                    )
                    for item, chat in tasks
                ],
            )

    async def history(self, uid: str, chat_uid: str) -> History:
        """只读本人的固定运行，不投影其他会话中的工具证据。"""
        async with self.db.sessions() as session:
            repo = Repository(session, self.actor)
            chat = await repo.chat(await repo.bot(uid), chat_uid, lock=False)
            rows = await session.execute(
                select(
                    Run,
                    AgentThread.uid,
                    case(
                        (AgentProfileAccess.visible_condition(self.actor), AgentProfile.uid),
                        else_=None,
                    ),
                )
                .options(
                    load_only(
                        Run.uid, Run.status, Run.inputs, Run.result, Run.attempt, Run.created_at
                    )
                )
                .join(Turn, Turn.run_id == Run.id)
                .join(AgentRun, AgentRun.run_id == Run.id)
                .join(AgentThread, AgentThread.id == AgentRun.thread_id)
                .join(AgentProfile, AgentProfile.id == AgentThread.profile_id)
                .where(
                    Turn.chat_id == chat.id,
                    Run.tenant_id == self.tenant,
                    Run.actor_id == self.actor.internal_id,
                )
                .order_by(Turn.id.desc())
                .limit(Limits.HISTORY + 1)
            )
            turns = [
                TurnView(
                    uid=row.uid,
                    status=row.status,
                    content=str(row.inputs["input"]) if agent else "此轮绑定的 Agent 已不可见",
                    output=result_text(row) if agent else "",
                    thread_uid=thread,
                    agent_uid=agent or "",
                    attempt=row.attempt,
                    created_at=row.created_at,
                )
                for row, thread, agent in rows
            ]
            origin, dest = aliased(Chat), aliased(Chat)
            sender, receiver = aliased(Bot), aliased(Bot)
            # 两条方向索引分别取最近的键，再统一排序和关联，仅多取一条判断截断。
            directions = []
            for direction in (Message.source_chat_id, Message.target_chat_id):
                branch = (
                    select(Message.id)
                    .where(direction == chat.id, Message.tenant_id == self.tenant)
                    .order_by(Message.id.desc())
                    .limit(Limits.HISTORY + 1)
                    .subquery()
                )
                directions.append(select(branch.c.id))
            combined = union_all(*directions).subquery()
            recent = (
                select(combined.c.id)
                .order_by(combined.c.id.desc())
                .limit(Limits.HISTORY + 1)
                .subquery()
            )
            messages = await session.execute(
                select(Message, Chain.uid, sender.name, receiver.name)
                .join(recent, recent.c.id == Message.id)
                .join(Chain, Chain.id == Message.chain_id)
                .join(origin, origin.id == Message.source_chat_id)
                .join(dest, dest.id == Message.target_chat_id)
                .join(sender, sender.id == origin.bot_id)
                .join(receiver, receiver.id == dest.bot_id)
                .order_by(Message.id.desc())
                .limit(Limits.HISTORY + 1)
            )
            latest = messages.all()
            thread_uid = (
                await session.scalar(
                    select(AgentThread.uid).where(AgentThread.id == chat.thread_id)
                )
                if chat.thread_id
                else None
            )
            return History(
                chat=ChatView(
                    uid=chat.uid,
                    title=chat.title,
                    home=chat.scope_key == Limits.HOME,
                    thread_uid=thread_uid,
                ),
                turns=turns[: Limits.HISTORY][::-1],
                turns_truncated=len(turns) > Limits.HISTORY,
                messages_truncated=len(latest) > Limits.HISTORY,
                messages=[
                    MessageView(
                        uid=msg.uid,
                        kind=msg.kind,
                        content=msg.content,
                        pending=msg.pending,
                        source=source,
                        target=target,
                        correlation_id=chain,
                        hop_depth=msg.hop_depth,
                    )
                    for msg, chain, source, target in latest[: Limits.HISTORY]
                ][::-1],
            )


def vars_public(bot: Bot) -> dict[str, object]:
    """显式列出允许返回的角色设置，避免内部键流出。"""
    return {
        field: getattr(bot, field)
        for field in (*BotInput.model_fields, "uid")
        if field != "agent_uid"
    }
