"""Profile可见性唯一规则：租户共享或拥有者私有，身份/启停始终实时校验。"""
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_platform.bootstrap.identifiers import parse_public_uid
from agent_platform.modules.agents.models import AgentProfile, AgentRun, AgentThread
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.runs.models import RunSnapshot
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.shared.contracts import DomainError

if TYPE_CHECKING:
    from agent_platform.bootstrap.database import Database


class AgentProfileAccess:
    """拥有者不会自动获得操作权限，也没有管理员/服务身份的隐式private旁路。"""

    @staticmethod
    def visible_condition(actor: Actor) -> ColumnElement[bool]:
        """供列表count、详情和相关子资源EXISTS共用；不可见与不存在同为404。"""
        return and_(AgentProfile.tenant_id == actor.tenant_id,
                    or_(AgentProfile.visibility == "tenant", AgentProfile.owner_id == actor.internal_id))

    @classmethod
    async def require(cls, session: AsyncSession, profile_id: str, actor: Actor,
                      *, execution: bool = False, lock: bool = False) -> AgentProfile:
        """查询当前访问事实；execution还需EXECUTE和启用，不改固定运行内容。"""
        actor.require(Permission.READ)
        query = select(AgentProfile).where(AgentProfile.uid == parse_public_uid(profile_id), cls.visible_condition(actor)).execution_options(populate_existing=True)
        row = await session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise DomainError("AGENT_NOT_FOUND", "Agent 不存在", 404)
        if execution:
            actor.require(Permission.EXECUTE)
            if row.deleted_at is not None:
                raise DomainError("AGENT_DELETED", "Agent 已删除，仅可查看历史记录", 409)
            if not row.enabled:
                raise DomainError("AGENT_DISABLED", "Agent 已停用", 403)
        return row

    @classmethod
    async def require_by_id(cls, session: AsyncSession, internal_id: int, actor: Actor,
                            *, execution: bool = False, lock: bool = False) -> AgentProfile:
        """服务端父引用按数字键检查同一权限，不把数字键当公开请求解释。"""
        actor.require(Permission.READ)
        query = select(AgentProfile).where(AgentProfile.id == internal_id, cls.visible_condition(actor)).execution_options(populate_existing=True)
        row = await session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise DomainError("AGENT_NOT_FOUND", "Agent 不存在", 404)
        if execution:
            actor.require(Permission.EXECUTE)
            if row.deleted_at is not None:
                raise DomainError("AGENT_DELETED", "Agent 已删除，仅可查看历史记录", 409)
            if not row.enabled:
                raise DomainError("AGENT_DISABLED", "Agent 已停用", 403)
        return row

    @classmethod
    async def require_run(
        cls, session: AsyncSession, claim: RunClaim, *, database: "Database | None" = None
    ) -> Actor:
        """调用方持有run fence；实时身份与接受时权限取交集，在短事务中检查Profile。

        Workflow 子 Agent 复制了父应用的固定授权，但应用停用或撤权后必须在
        Worker、模型和工具边界重新核验。database 由运行时入口注入，普通管理
        读取仍可只使用当前会话。
        """
        authorized_application = False
        if database is not None:
            from agent_platform.modules.applications.execution import ApplicationExecutionGuard

            # 持有 Run 排他锁时不能用第二个连接读取同一行。授权同事务复核，
            # 避免 SQL Server 在未启用快照隔离时自阻塞。
            authorized_application = await ApplicationExecutionGuard(database).check_in_session(
                session, claim.context, sending_result=False
            )
        identity = await session.scalar(select(Identity).where(
            Identity.uid == parse_public_uid(claim.context.actor_id), Identity.tenant_id == claim.context.tenant_id,
            Identity.enabled.is_(True)))
        if identity is None:
            raise DomainError("IDENTITY_REVOKED", "运行身份已停用", 403)
        current = await AuthorizationReader(session).actor(identity)
        workflow_child = await session.scalar(
            select(RunSnapshot.id).where(
                RunSnapshot.run_id == claim.internal_id,
                RunSnapshot.snapshot_key == "workflow:parent",
            )
        )
        actor = current.model_copy(update={
            "permissions": current.permissions & claim.context.permissions,
            # Workflow 子 Agent 的固定 Profile 已由父节点接受，运行时只开放
            # 这次内部复核所需读取能力，不给应用服务身份写入 READ。
            # 只有外部应用服务身份可获得固定 Workflow 子节点的窄读取能力。
            # 人工账号或内部服务即使持有旧 workflow:parent 快照，也必须
            # 继续经过实时 READ 撤权校验。
            "workflow_runtime_read": (
                (workflow_child is not None or (authorized_application and "bot_context" in claim.bundle))
                and identity.kind == "service"
                and identity.service_purpose == "application"
            ),
        })
        profile_id = claim.bundle.get("profile_id")
        if not isinstance(profile_id, str):
            raise DomainError("AGENT_NOT_FOUND", "Agent 不存在", 404)
        associated = await session.scalar(select(AgentThread.id).join(AgentRun, AgentRun.thread_id == AgentThread.id).where(
            AgentRun.run_id == claim.internal_id, AgentThread.profile_id == select(AgentProfile.id).where(AgentProfile.uid == parse_public_uid(profile_id)).scalar_subquery(),
            AgentThread.tenant_id == actor.tenant_id, AgentThread.actor_id == actor.internal_id))
        if associated is None:
            raise DomainError("AGENT_NOT_FOUND", "Agent 不存在", 404)
        if "bot_context" in claim.bundle and not authorized_application:
            from agent_platform.modules.bots.access import require_personal_turn

            await require_personal_turn(session, claim, actor, associated)
        await cls.require(session, profile_id, actor, execution=True, lock=True)
        return actor
