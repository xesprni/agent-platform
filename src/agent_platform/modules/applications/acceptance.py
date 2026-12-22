"""外部事件接受的窄扩展点；同事务校验入口并固定运行归属。"""
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.modules.applications.schemas import ApplicationAccessContext
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import RunOrigin


class EvaluationAcceptanceGate(Protocol):
    """应用授权先复核；实现不得提交事务或在持锁期间访问外部系统。"""
    @property
    def origin(self) -> RunOrigin:
        """由可信事件入口固定来源，不取客户端字段。"""
        ...

    async def check(self, session: AsyncSession, access: ApplicationAccessContext) -> None:
        """接受前锁定并复核入口状态，锁保持到运行提交。"""
        ...

    async def record(self, session: AsyncSession, run: Run, *, is_new: bool) -> None:
        """运行接受后写入同事务归属，幂等冲突必须拒绝。"""
        ...
