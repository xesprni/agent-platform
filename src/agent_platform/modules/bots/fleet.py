"""角色、记忆和工作台查询。目录使用有界批量投影，避免循环查询。"""

from collections import defaultdict

from sqlalchemy import case, func, or_, select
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
                select(Bot, AgentProfile.uid, counts)
                .join(AgentProfile, AgentProfile.id == Bot.profile_id)
                .where(
                    Bot.tenant_id == self.tenant,
                    Bot.owner_id == actor.internal_id,
                    Bot.archived.is_(False),
                    AgentProfileAccess.visible_condition(actor),
                )
                .order_by(Bot.id)
                .limit(Limits.PAGE)
            )
            bots = [
                ProfileView.model_validate({**vars_public(bot), "agent_uid": uid, "needs": count})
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
                .limit(Limits.PAGE)
            )
            apps = []
            if actor.is_admin:
                apps = [
                    Named(uid=uid, name=name)
                    for uid, name in await session.execute(
                        select(Application.uid, Application.name)
                        .where(Application.tenant_id == self.tenant, Application.enabled.is_(True))
                        .order_by(Application.id)
                        .limit(Limits.PAGE)
                    )
                ]
            return Team(
                bots=bots,
                applications=apps,
                admin=actor.is_admin,
                agents=[
                    AgentChoice(uid=uid, name=name, revision=revision)
                    for uid, name, revision in choices
                ],
            )

    async def save(self, command: BotInput, uid: str | None = None) -> View:
        """发布修订、伙伴和应用名单与设置一起核验。"""
        self.actor.require(Permission.EDIT)
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            await repo.serialize()
            bot = (
                await repo.bot(uid, write=True)
                if uid
                else Bot(
                    tenant_id=self.tenant, owner_id=self.actor.internal_id, uid=new_id(), revision=0
                )
            )
            check_revision(bot.revision, command.revision)
            profile = await AgentProfileAccess.require(
                session, str(command.agent_uid), self.actor, execution=True, lock=True
            )
            published = await session.scalar(
                select(AgentProfileRevision.published).where(
                    AgentProfileRevision.profile_id == profile.id,
                    AgentProfileRevision.revision == command.agent_revision,
                )
            )
            if not published:
                raise DomainError("BOT_UNPUBLISHED", "请选择已发布的 Agent 修订", 409)
            partners = [str(item) for item in command.partners]
            apps = [str(item) for item in command.applications]
            if partners:
                found = await session.scalars(
                    select(Bot.uid).where(
                        Bot.tenant_id == self.tenant,
                        Bot.owner_id == self.actor.internal_id,
                        Bot.archived.is_(False),
                        Bot.uid.in_(partners),
                    )
                )
                if bot.uid in partners or set(found) != set(partners):
                    raise missing()
            if apps or command.external or (uid and bot.external):
                self.actor.require(Permission.APPLICATIONS_MANAGE)
                if command.external and (profile.visibility != "tenant" or not apps):
                    raise DomainError("BOT_GRANT", "请绑定租户共享 Agent 并选择接入应用", 422)
                found = await session.scalars(
                    select(Application.uid).where(
                        Application.tenant_id == self.tenant,
                        Application.uid.in_(apps),
                        Application.enabled.is_(True),
                    )
                )
                if set(found) != set(apps):
                    raise missing()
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
                .limit(Limits.PAGE)
            )
            chats = [
                ChatView(uid=c.uid, home=c.scope_key == Limits.HOME, title=c.title, thread_uid=t)
                for c, t in rows
            ]
            memories = await session.scalars(
                select(Memory)
                .where(Memory.bot_id == bot.id, Memory.tenant_id == self.tenant)
                .order_by(Memory.id.desc())
                .limit(Limits.PAGE)
            )
            remotes = await session.scalars(
                select(Remote)
                .options(load_only(Remote.uid, Remote.name))
                .where(
                    Remote.bot_id == bot.id,
                    Remote.tenant_id == self.tenant,
                    Remote.enabled.is_(True),
                )
                .order_by(Remote.id)
                .limit(Limits.PAGE)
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
                    .limit(Limits.PAGE)
                )
            ).all()
            notes: dict[int, list[str]] = defaultdict(list)
            if tasks:
                for key, note in await session.execute(
                    select(ItemEvent.item_id, ItemEvent.note)
                    .where(
                        ItemEvent.item_id.in_([item.id for item, _ in tasks]),
                        ItemEvent.tenant_id == self.tenant,
                    )
                    .order_by(ItemEvent.id.desc())
                    .limit(Limits.PAGE)
                ):
                    notes[key].append(note)
            return Workspace(
                chats=chats,
                memories=[
                    MemoryView.model_validate(record, from_attributes=True) for record in memories
                ],
                remotes=[Named.model_validate(row) for row in remotes],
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
                        events=notes[item.id],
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
                select(Run, AgentThread.uid)
                .options(
                    load_only(
                        Run.uid, Run.status, Run.inputs, Run.result, Run.attempt, Run.created_at
                    )
                )
                .join(Turn, Turn.run_id == Run.id)
                .join(AgentRun, AgentRun.run_id == Run.id)
                .join(AgentThread, AgentThread.id == AgentRun.thread_id)
                .where(
                    Turn.chat_id == chat.id,
                    Run.tenant_id == self.tenant,
                    Run.actor_id == self.actor.internal_id,
                )
                .order_by(Turn.id.desc())
                .limit(Limits.HISTORY)
            )
            turns = [
                TurnView(
                    uid=row.uid,
                    status=row.status,
                    content=str(row.inputs["input"]),
                    output=result_text(row),
                    thread_uid=thread,
                    attempt=row.attempt,
                    created_at=row.created_at,
                )
                for row, thread in rows
            ]
            origin, dest = aliased(Chat), aliased(Chat)
            sender, receiver = aliased(Bot), aliased(Bot)
            messages = await session.execute(
                select(Message, Chain.uid, sender.name, receiver.name)
                .join(Chain, Chain.id == Message.chain_id)
                .join(origin, origin.id == Message.source_chat_id)
                .join(dest, dest.id == Message.target_chat_id)
                .join(sender, sender.id == origin.bot_id)
                .join(receiver, receiver.id == dest.bot_id)
                .where(
                    Message.tenant_id == self.tenant, or_(origin.id == chat.id, dest.id == chat.id)
                )
                .order_by(Message.id.desc())
                .limit(Limits.HISTORY)
            )
            return History(
                turns=turns[::-1],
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
                    for msg, chain, source, target in messages
                ][::-1],
            )


def vars_public(bot: Bot) -> dict[str, object]:
    """显式列出允许返回的角色设置，避免内部键流出。"""
    return {
        field: getattr(bot, field)
        for field in (*BotInput.model_fields, "uid")
        if field != "agent_uid"
    }
