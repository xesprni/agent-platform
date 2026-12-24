"""工作台按租户和拥有者双重定位。写入按角色主键升序加锁，身份只由引用守卫取共享锁。"""

from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentProfile, AgentThread
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError

from .models import Bot, Chat, Item, Message, Turn
from .schemas import Limits, State

# 按 UID 定位时走唯一索引。按拥有者扫描会在 SQL Server 等待同一团队的无关写锁。
ROLE_LOOKUP: Final = "WITH (FORCESEEK (uq_bot_profile_uid (uid)))"


def missing() -> DomainError:
    """权限不足与未知资源对外不可区分。"""
    return DomainError("BOT_NOT_FOUND", "角色或记录不存在", 404)


def check_revision(actual: int, expected: int) -> None:
    """依赖调用方行锁，拒绝过期编辑或重复决策。"""
    if actual != expected:
        raise DomainError("BOT_CONFLICT", "记录已变化，请刷新后重试", 409)


def check_enabled(bot: Bot) -> None:
    """已关闭角色仅允许维护与历史读取。"""
    if not bot.enabled or bot.archived:
        raise DomainError("BOT_DISABLED", "角色已停用", 403)


class Repository:
    """由用例管理提交和回滚。外部应用只能通过独立的任务授权入口。"""

    def __init__(self, session: AsyncSession, actor: Actor):
        self.session = session
        self.actor = actor
        self.tenant = actor.tenant_id

    async def roles(self, uids: set[str]) -> dict[str, Bot]:
        """先无锁定位，主键升序逐行锁定并刷新，不能依赖优化器按 ORDER BY 取锁。"""
        self.actor.require(Permission.READ)
        self.actor.require(Permission.EDIT)
        ids = await self.session.scalars(
            select(Bot.id)
            .with_hint(Bot, ROLE_LOOKUP, "mssql")
            .where(
                Bot.uid.in_([parse_public_uid(u) for u in uids]),
                Bot.owner_id == self.actor.internal_id,
                Bot.tenant_id == self.tenant,
            )
        )
        return await lock_roles(self.session, self.tenant, set(ids), self.actor.internal_id)

    async def bot(self, uid: str, *, write: bool = False) -> Bot:
        """仅允许查看和维护自己创建的角色。"""
        self.actor.require(Permission.READ)
        if write:
            row = (await self.roles({uid})).get(parse_public_uid(uid) or "")
        else:
            row = await self.session.scalar(
                select(Bot).where(
                    Bot.uid == parse_public_uid(uid),
                    Bot.owner_id == self.actor.internal_id,
                    Bot.tenant_id == self.tenant,
                    Bot.archived.is_(False),
                )
            )
        if row is None:
            raise missing()
        return row

    async def chat(self, bot: Bot, uid: str, *, lock: bool = True) -> Chat:
        """主页也必须校验角色关系。"""
        query = select(Chat).where(
            Chat.bot_id == bot.id,
            Chat.application_id.is_(None),
            Chat.tenant_id == self.tenant,
            Chat.scope_key == Limits.HOME
            if uid == Limits.HOME
            else Chat.uid == parse_public_uid(uid),
        )
        row = await self.session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise missing()
        return row

    def audit(
        self, action: str, uid: str, detail: str = "", *, application_id: str | None = None
    ) -> None:
        """身份和资源来自已验证上下文，不写入秘密及记忆原文。"""
        record_audit(
            self.session,
            self.actor,
            AuditEvent(
                action=f"bot.{action}",
                resource_id=uid,
                application_id=application_id,
                payload={"detail": detail},
            ),
        )


async def current_item(session: AsyncSession, chat: Chat) -> Item | None:
    """调用方已锁定会话。主页的已结事项仅保留历史，不再约束下一次对话。"""
    query = select(Item).where(
        Item.chat_id == chat.id, Item.bot_id == chat.bot_id, Item.tenant_id == chat.tenant_id
    )
    if chat.scope_key == Limits.HOME:
        query = query.where(Item.state.not_in((State.CANCELED, State.DONE)))
    return await session.scalar(query.order_by(Item.id.desc()).limit(1).with_for_update())


async def require_independent(session: AsyncSession, chat: Chat) -> None:
    """待回报的子会话只可由受信工具延续链，禁止手动替换最后一轮或重置预算。"""
    if await session.scalar(
        select(Message.id)
        .where(
            Message.tenant_id == chat.tenant_id,
            Message.target_chat_id == chat.id,
            Message.pending.is_(True),
        )
        .limit(1)
    ):
        raise DomainError("BOT_PENDING", "此会话正在执行委派，请等待回报", 409)


async def lock_roles(
    session: AsyncSession,
    tenant: str,
    identifiers: set[int],
    owner: int | None = None,
    *,
    include_archived: bool = False,
) -> dict[str, Bot]:
    """只锁本次动作涉及的角色，单角色和跨角色使用同一主键路径。"""
    rows = {}
    for identifier in sorted(identifiers):
        role = await session.get(Bot, identifier, with_for_update=True, populate_existing=True)
        if (
            role
            and role.tenant_id == tenant
            and (include_archived or not role.archived)
            and (owner is None or role.owner_id == owner)
        ):
            rows[role.uid] = role
    return rows


async def lock_engine(session: AsyncSession, chat: Chat, profiles: set[int]) -> None:
    """在角色、会话和任务之后锁现有线程及引擎。新建线程在提交前不可见。"""
    if chat.thread_id:
        thread = await session.get(
            AgentThread, chat.thread_id, with_for_update=True, populate_existing=True
        )
        if not thread or thread.tenant_id != chat.tenant_id:
            raise missing()
        profiles = profiles | {thread.profile_id}
    for identifier in sorted(profiles):
        await session.get(AgentProfile, identifier, with_for_update=True, populate_existing=True)


async def lock_claim(session: AsyncSession, claim: RunClaim, partner: str | None = None) -> None:
    """令牌校验之前固定角色锁序。路径和线程都从已接受的 Turn 获取，锁后由授权层复核。"""
    if Limits.SNAPSHOT not in getattr(claim, "bundle", {}):
        return
    tenant = claim.context.tenant_id
    turn = await session.scalar(
        select(Turn).where(Turn.run_id == claim.internal_id, Turn.tenant_id == tenant)
    )
    if not turn or not turn.path:
        raise missing()
    names = set(turn.path[-2:])
    if partner:
        names.add(partner)
    ids = set(
        await session.scalars(
            select(Bot.id)
            .with_hint(Bot, ROLE_LOOKUP, "mssql")
            .where(Bot.uid.in_(names), Bot.tenant_id == tenant)
        )
    )
    bots = await lock_roles(session, tenant, ids)
    if names != set(bots) or len({role.owner_id for role in bots.values()}) != 1:
        raise missing()
    chat = await session.get(Chat, turn.chat_id, with_for_update=True, populate_existing=True)
    if not chat or chat.bot_id != bots[turn.path[-1]].id or chat.last_run_id != turn.run_id:
        raise missing()
    await current_item(session, chat)
    await lock_engine(session, chat, {row.profile_id for row in bots.values()})


def audit_actor(identity: Identity) -> Actor:
    """仅供归因，失权身份也保留拒绝审计，绝不用于执行。"""
    return Actor(
        id=identity.uid,
        internal_id=identity.id,
        tenant_id=identity.tenant_id,
        username=identity.username,
        permissions=frozenset(),
    )
