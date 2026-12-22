"""运行测试按公开身份定位共享键扩展，保持夹具与生产键语义一致。"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.models import AgentRun
from agent_platform.modules.agents.usage_models import AgentModelRequestUsage
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run


async def extension_by_uid(session: AsyncSession, uid: str) -> AgentRun:
    """已受理的测试运行必须有唯一扩展，缺失时在读取处直接失败。"""
    statement = (
        select(AgentRun)
        .join(Run, Run.id == AgentRun.run_id)
        .where(Run.uid == uid)
        .execution_options(populate_existing=True)
    )
    return (await session.scalars(statement)).one()


async def usage_by_uid(session: AsyncSession, uid: str, call_index: int) -> AgentModelRequestUsage | None:
    """模型请求账本保留数字运行父键，测试从公开身份读取固定序号。"""
    return await session.scalar(select(AgentModelRequestUsage).join(Run, Run.id == AgentModelRequestUsage.run_id).where(Run.uid == uid, AgentModelRequestUsage.call_index == call_index))


async def human_access_token(database: "Database", settings: "Settings", actor: "Actor") -> str:
    """为新建的隔离测试账号设置密码、完成 MFA 绑定并取得业务会话。"""
    import asyncio

    from identity_fixtures import enroll_test_account
    from pwdlib import PasswordHash

    from agent_platform.modules.identity.models import Identity
    from agent_platform.modules.identity.schemas import LoginCommand

    password = "runtime-fixture-password"
    password_hash = await asyncio.to_thread(PasswordHash.recommended().hash, password)
    async with database.sessions.begin() as session:
        identity = await session.get(Identity, actor.internal_id)
        assert identity is not None and identity.kind == "human"
        identity.password_hash = password_hash
    grant = await enroll_test_account(
        database, settings, LoginCommand(username=actor.username, password=password, tenant_id=actor.tenant_id)
    )
    return grant.response.access_token
