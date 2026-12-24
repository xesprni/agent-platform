"""工作台按租户和拥有者双重定位。跨角色写先锁身份行，随后锁角色、会话与链。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError

from .models import Bot, Chat, Item, Message
from .schemas import Limits, State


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

    async def serialize(self) -> None:
        """串行同一拥有者的跨角色写，避免双向派发发生锁序反转。"""
        self.actor.require(Permission.EXECUTE)
        current = await self.session.scalar(
            select(Identity)
            .where(
                Identity.id == self.actor.internal_id,
                Identity.tenant_id == self.tenant,
                Identity.uid == self.actor.id,
                Identity.enabled.is_(True),
            )
            .with_for_update()
        )
        if not current or current.kind != "human":
            raise missing()

    async def bot(self, uid: str, *, write: bool = False) -> Bot:
        """仅允许查看和维护自己创建的角色。"""
        self.actor.require(Permission.READ)
        query = select(Bot).where(
            Bot.uid == parse_public_uid(uid),
            Bot.owner_id == self.actor.internal_id,
            Bot.tenant_id == self.tenant,
            Bot.archived.is_(False),
        )
        if write:
            self.actor.require(Permission.EDIT)
            query = query.with_for_update()
        row = await self.session.scalar(query)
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

    def audit(self, action: str, uid: str, detail: str = "") -> None:
        """身份和资源来自已验证上下文，不写入秘密及记忆原文。"""
        record_audit(
            self.session,
            self.actor,
            AuditEvent(action=f"bot.{action}", resource_id=uid, payload={"detail": detail}),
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
