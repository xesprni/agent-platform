"""任务状态机。人工卡片、暂停批次和决策都随同一应用事务提交。"""

from typing import Final

from sqlalchemy import select

from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.schemas import ResumeAgentCommand
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import TERMINAL_STATUSES, Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import MetricsRecorder
from agent_platform.shared.schemas import JsonObject

from .models import Bot, Chat, Item, ItemEvent
from .repository import (
    Repository,
    check_enabled,
    check_revision,
    current_item,
    lock_claim,
    lock_engine,
    missing,
    require_independent,
)
from .runtime import Fixed, Request, Runtime
from .schemas import ChatInput, Limits, Question, Send, State, Transition, View


class Progress:
    """只接受转换表中的边。同态仅允许追加备注。"""

    NEXT: Final = {
        State.PLANNED: {State.ACTIVE, State.CANCELED},
        State.ACTIVE: {State.WAIT, State.NEEDS, State.DONE, State.CANCELED},
        State.WAIT: {State.ACTIVE, State.NEEDS, State.CANCELED},
        State.NEEDS: {State.ACTIVE, State.CANCELED},
        State.DONE: set(),
        State.CANCELED: set(),
    }

    @classmethod
    def validate(cls, current: State, change: Transition) -> None:
        """终态不可逆，确认必须附问题，回答必须有正文。"""
        if (
            current == change.state
            and current in (State.ACTIVE, State.WAIT)
            and change.note.strip()
            and not change.prompt
        ):
            return
        if change.state not in cls.NEXT[current] or (change.state == State.NEEDS) != (
            change.prompt is not None
        ):
            raise DomainError("BOT_STATE", "当前任务不能这样变更", 409)
        if current == State.NEEDS and change.state == State.ACTIVE and not change.note.strip():
            raise DomainError("BOT_ANSWER", "请填写回复", 422)

    @classmethod
    def start(cls, repo: Repository, item: Item | None) -> None:
        """首次发言、直接委派或历史计划收到回报都要先进入执行态。"""
        if item and item.state == State.PLANNED:
            cls.apply(repo, item, Transition(revision=item.revision, state=State.ACTIVE))

    @staticmethod
    def record(repo: Repository, item: Item, note: str) -> None:
        """所有状态转换保存可追溯的执行身份。"""
        repo.session.add(
            ItemEvent(
                tenant_id=repo.tenant,
                item_id=item.id,
                actor_id=repo.actor.internal_id,
                state=item.state,
                note=note,
            )
        )
        repo.audit("item." + item.state, item.uid, str(item.revision))

    @classmethod
    def apply(
        cls, repo: Repository, item: Item, change: Transition, attempt: int | None = None
    ) -> None:
        """锁内校验所见修订，禁止重复消费。"""
        check_revision(item.revision, change.revision)
        cls.validate(State(item.state), change)
        item.revision += 1
        item.state = change.state
        item.attempt = attempt
        prompt = change.prompt
        item.question = prompt.question if prompt else ""
        item.context = prompt.context if prompt else ""
        item.choices = prompt.choices if prompt else []
        cls.record(repo, item, item.question or change.note or change.state.value)


async def create_chat(
    repo: Repository, bot: Bot, command: ChatInput, *, active: bool = False
) -> Chat:
    """创建独立逻辑会话，首次发言才创建底层引擎会话。"""
    check_enabled(bot)
    chat = Chat(bot_id=bot.id, tenant_id=repo.tenant, title=command.title, scope_key=new_id())
    repo.session.add(chat)
    await repo.session.flush()
    if command.done_means:
        item = Item(
            tenant_id=repo.tenant,
            bot_id=bot.id,
            chat_id=chat.id,
            title=chat.title,
            done_means=command.done_means,
            state=State.ACTIVE if active else State.PLANNED,
        )
        repo.session.add(item)
        await repo.session.flush()
        Progress.record(repo, item, chat.title)
    repo.audit("chat.create", chat.uid)
    return chat


class Tasks:
    """同一用户的个人对话和决策入口。"""

    def __init__(self, db: Database, actor: Actor, metrics: MetricsRecorder | None = None):
        self.metrics = metrics
        self.db = db
        self.actor = actor

    async def create(self, uid: str, command: ChatInput) -> View:
        """每次新建都隔离上下文。"""
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            chat = await create_chat(repo, await repo.bot(uid, write=True), command)
            return View(uid=chat.uid)

    async def send(self, uid: str, chat_uid: str, command: Send) -> View:
        """任务首次执行自动开始，不能用普通消息越过确认。"""
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            bot = await repo.bot(uid, write=True)
            chat = await repo.chat(bot, chat_uid)
            await require_independent(session, chat)
            task = await current_item(session, chat)
            if task and task.state in (State.NEEDS, State.DONE, State.CANCELED):
                raise DomainError("BOT_STATE", "请先处理任务状态", 409)
            Progress.start(repo, task)
            run = await Runtime(self.db, repo).accept(
                bot, chat, Request(key=str(command.request_id), content=command.content)
            )
        self.db.wake_run("AGENT", run)
        return View(uid=run)

    async def transition(self, uid: str, item_uid: str, command: Transition) -> View:
        """恢复固定 SDK 批次或为人工任务生成唯一后续运行；取消同时停止底层运行。"""
        if command.state == State.CANCELED:
            from .cancellation import Cancellation

            await Cancellation(
                self.db, self.actor, RunService(self.db, self.db.settings, metrics=self.metrics)
            ).item(uid, item_uid, command)
            return View(uid=item_uid)
        wake = None
        async with self.db.sessions.begin() as session:
            repo = Repository(session, self.actor)
            bot = await repo.bot(uid, write=True)
            chat_id = await session.scalar(
                select(Item.chat_id).where(
                    Item.bot_id == bot.id,
                    Item.uid == parse_public_uid(item_uid),
                    Item.tenant_id == repo.tenant,
                )
            )
            if chat_id is None:
                raise missing()
            chat = await session.get(Chat, chat_id, with_for_update=True)
            if not chat or chat.application_id is not None or chat.bot_id != bot.id:
                raise missing()
            item = await current_item(session, chat)
            if (
                not item
                or item.uid != parse_public_uid(item_uid)
                or item.run_id != chat.last_run_id
            ):
                raise DomainError("BOT_CONFLICT", "任务或关联运行已变化", 409)
            await lock_engine(session, chat, {bot.profile_id})
            if command.state in (State.NEEDS, State.DONE):
                # 人工操作不能取代运行中 SDK 的中断，也不能绕过子会话的回报。
                await require_independent(session, chat)
                if (
                    chat.last_run_id
                    and await session.scalar(
                        select(Run.status).where(Run.id == chat.last_run_id).with_for_update()
                    )
                    not in TERMINAL_STATUSES
                ):
                    raise DomainError("THREAD_BUSY", "请等待当前运行结束", 409)
            before, attempt = item.state, item.attempt
            Progress.apply(repo, item, command)
            run_uid = (
                await session.scalar(
                    select(Run.uid).where(
                        Run.id == chat.last_run_id,
                        Run.actor_id == self.actor.internal_id,
                        Run.tenant_id == repo.tenant,
                    )
                )
                if chat.last_run_id
                else None
            )
            if before == State.NEEDS and command.state == State.ACTIVE:
                check_enabled(bot)
                if attempt is not None:
                    if not run_uid:
                        raise missing()
                    await ConversationService(self.db, self.db.settings).resume(
                        run_uid,
                        ResumeAgentCommand(decision="reject", expected_attempt=attempt),
                        self.actor,
                        transaction=session,
                        bot_answer=command.note,
                    )
                    wake = run_uid
                else:
                    wake = await Runtime(self.db, repo).accept(
                        bot,
                        chat,
                        Request(
                            key=f"decision:{item.uid}:{command.revision}",
                            content="用户决策：" + command.note,
                        ),
                    )
        if wake:
            self.db.wake_run("AGENT", wake)
        return View(uid=item_uid)


async def pause_question(db: Database, claim: RunClaim, payload: JsonObject) -> bool:
    """只接受单个工具中断，混合审批批次绝不能由回答代替授权。"""
    interrupts = payload.get("interrupts")
    if not isinstance(interrupts, list) or not any(
        isinstance(v, dict) and "bot_question" in v for v in interrupts
    ):
        return False
    if len(interrupts) != 1 or not isinstance(interrupts[0], dict):
        raise DomainError("BOT_BATCH", "决策问题须单独发起", 409)
    prompt = Question.model_validate(interrupts[0]["bot_question"])
    fixed = Fixed.model_validate(claim.bundle[Limits.SNAPSHOT])
    async with db.sessions.begin() as session:
        from agent_platform.modules.agents.profile_access import AgentProfileAccess

        await lock_claim(session, claim)
        actor = await AgentProfileAccess.require_run(session, claim, database=db)
        repo = Repository(session, actor)
        bot = await repo.bot(fixed.bot, write=True)
        chat = await repo.chat(bot, fixed.chat)
        if chat.last_run_id != claim.internal_id:
            raise missing()
        item = await current_item(session, chat)
        if not item:
            item = Item(
                tenant_id=repo.tenant,
                bot_id=bot.id,
                chat_id=chat.id,
                title=prompt.question,
                run_id=claim.internal_id,
                done_means="根据确认结果继续",
                state=State.ACTIVE,
            )
            session.add(item)
            await session.flush()
        if item.run_id != claim.internal_id:
            raise missing()
        Progress.apply(
            repo,
            item,
            Transition(revision=item.revision, state=State.NEEDS, prompt=prompt),
            claim.attempt,
        )
        await RunService(db, db.settings).pause(claim, payload, transaction=session)
    return True


async def settle_home(db: Database, run_id: int, tenant: str) -> None:
    """只收口当前主页运行绑定的事项。若还有委派则由最后一次回报续接并收口。"""
    from agent_platform.modules.identity.models import Identity
    from agent_platform.modules.runs.models import RunStatus

    from .models import Message, Turn
    from .repository import audit_actor

    async with db.sessions.begin() as session:
        route = (
            await session.execute(
                select(Chat.id, Chat.bot_id)
                .join(Turn, Turn.chat_id == Chat.id)
                .where(
                    Turn.run_id == run_id,
                    Chat.tenant_id == tenant,
                    Chat.scope_key == Limits.HOME,
                    Chat.application_id.is_(None),
                )
            )
        ).one_or_none()
        if not route:
            return
        bot = await session.get(Bot, route[1], with_for_update=True)
        chat = await session.get(Chat, route[0], with_for_update=True)
        if not bot or not chat or chat.last_run_id != run_id:
            return
        task = await current_item(session, chat)
        if not task or task.run_id != run_id or task.state not in (State.ACTIVE, State.WAIT):
            return
        if await session.scalar(
            select(Message.id)
            .where(Message.source_chat_id == chat.id, Message.pending.is_(True))
            .limit(1)
        ):
            return
        status = await session.scalar(
            select(Run.status).where(Run.id == run_id, Run.actor_id == bot.owner_id)
        )
        owner = await session.get(Identity, bot.owner_id)
        if status not in TERMINAL_STATUSES or not owner:
            return
        repo = Repository(session, audit_actor(owner))
        if task.state == State.WAIT and status == RunStatus.SUCCEEDED:
            Progress.apply(
                repo, task, Transition(revision=task.revision, state=State.ACTIVE, note="收到结果")
            )
        Progress.apply(
            repo,
            task,
            Transition(
                revision=task.revision,
                state=State.DONE if status == RunStatus.SUCCEEDED else State.CANCELED,
                note="主页运行结束",
            ),
        )
