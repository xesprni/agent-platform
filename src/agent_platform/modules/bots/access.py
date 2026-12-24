"""运行时复查应用、角色、会话、服务主体的精确绑定，不给应用授予管理权限。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentRun, AgentThread
from agent_platform.modules.applications.models import Application
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError, ExecutionContext

from .models import Bot, Chat, Turn


async def application_run(
    session: AsyncSession, context: ExecutionContext, identity: Identity
) -> bool:
    """开放角色使用独立授权，必须存在可信 Turn，策略运行不能借此绕过撤权。"""
    binding = (
        await session.execute(
            select(Bot, Application.uid)
            .join(Chat, Chat.bot_id == Bot.id)
            .join(Application, Application.id == Chat.application_id)
            .join(Turn, Turn.chat_id == Chat.id)
            .join(Run, Run.id == Turn.run_id)
            .join(AgentRun, AgentRun.run_id == Run.id)
            .join(AgentThread, AgentThread.id == AgentRun.thread_id)
            .where(
                Bot.tenant_id == context.tenant_id,
                Bot.external.is_(True),
                Bot.enabled.is_(True),
                Bot.archived.is_(False),
                Run.kind == "AGENT",
                Run.uid == parse_public_uid(context.run_id),
                Run.tenant_id == context.tenant_id,
                Run.actor_id == identity.id,
                Run.client_id == identity.id,
                Chat.last_run_id == Run.id,
                Chat.tenant_id == context.tenant_id,
                Chat.thread_id == AgentThread.id,
                AgentThread.actor_id == identity.id,
                Application.service_identity_id == identity.id,
                Application.enabled.is_(True),
                Application.tenant_id == context.tenant_id,
            )
        )
    ).one_or_none()
    if not identity.enabled or not binding or binding[1] not in binding[0].applications:
        raise DomainError("APPLICATION_ACCESS_REVOKED", "应用运行缺少有效角色授权", 403)
    return True


async def require_personal_turn(
    session: AsyncSession, claim: RunClaim, actor: Actor, thread_id: int
) -> None:
    """精确绑定物理线程和当前运行。切换模型不影响已接受版本，撤销协作立即生效。"""
    binding = (
        await session.execute(
            select(Bot.uid, Turn.path)
            .join(Chat, Chat.bot_id == Bot.id)
            .join(Turn, Turn.chat_id == Chat.id)
            .where(
                Turn.run_id == claim.internal_id,
                Turn.tenant_id == actor.tenant_id,
                Chat.last_run_id == claim.internal_id,
                Chat.application_id.is_(None),
                Chat.thread_id == thread_id,
                Chat.tenant_id == actor.tenant_id,
                Bot.tenant_id == actor.tenant_id,
                Bot.owner_id == actor.internal_id,
                Bot.enabled.is_(True),
                Bot.archived.is_(False),
            )
        )
    ).one_or_none()
    if not binding or not binding[1] or binding[1][-1] != binding[0]:
        raise DomainError("BOT_REVOKED", "角色调用授权失效", 403)
    uid, path = binding
    if len(path) > 1:
        partners = await session.scalar(
            select(Bot.partners).where(
                Bot.tenant_id == actor.tenant_id,
                Bot.owner_id == actor.internal_id,
                Bot.enabled.is_(True),
                Bot.archived.is_(False),
                Bot.uid == path[-2],
            )
        )
        if not partners or uid not in partners:
            raise DomainError("BOT_REVOKED", "协作授权失效", 403)


async def require_unmanaged_thread(session: AsyncSession, thread_id: int) -> None:
    """新旧物理会话均只能从角色入口接受消息，避免绕过任务门禁污染历史。"""
    if await session.scalar(
        select(Turn.id)
        .join(AgentRun, AgentRun.run_id == Turn.run_id)
        .where(AgentRun.thread_id == thread_id)
        .limit(1)
    ):
        raise DomainError("BOT_THREAD", "请从助手工作台继续此对话", 409)
