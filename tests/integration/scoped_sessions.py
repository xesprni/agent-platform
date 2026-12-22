"""控制扫描的测试专属租户边界；不修改生产服务或数据库数据。

真实控制用例有意扫描全部就绪任务。共享本机库的测试必须在自己的Session
子类上补可信租户条件，避免改变其他验收对象；普通权限测试不使用此限制。
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.models import AgentThread
from agent_platform.modules.runs.models import Run
from agent_platform.modules.schedules.models import Schedule


@contextmanager
def tenant_scoped_scans(database: Database, tenant_id: str) -> Iterator[None]:
    """仅在本项扫描期间替换Session工厂，finally恢复且移除监听。

    tenant_id来自测试fixture创建的可信Actor。SQL、锁、分页和后续事务均仍由
    正常服务执行；不伪造扫描结果，不把该隔离用于验证生产权限逻辑。
    """

    class ScopedScanSession(Session):
        """独立监听器不会影响并行资源或其他测试的Session。"""

    def restrict(state: ORMExecuteState) -> None:
        if state.is_select:
            state.statement = state.statement.options(
                with_loader_criteria(Run, Run.tenant_id == tenant_id, include_aliases=True),
                with_loader_criteria(Schedule, Schedule.tenant_id == tenant_id, include_aliases=True),
                with_loader_criteria(AgentThread, AgentThread.tenant_id == tenant_id, include_aliases=True),
            )

    original = database.sessions
    event.listen(ScopedScanSession, "do_orm_execute", restrict)
    database.sessions = async_sessionmaker(
        database.engine, expire_on_commit=False, sync_session_class=ScopedScanSession
    )
    try:
        yield
    finally:
        database.sessions = original
        event.remove(ScopedScanSession, "do_orm_execute", restrict)
