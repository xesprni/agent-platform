"""组合容器的异步后台进程共用生命周期，独立命令沿用原有事件循环行为。"""

import asyncio
import signal
from collections.abc import Awaitable, Callable
from typing import Final

from agent_platform.entrypoints.runtime_health import Role, RolePhase, RuntimeHealth


class RoleHeartbeat:
    """在业务事件循环内定期报活，长批次可以正常等待 I/O，循环阻塞会使心跳过期。"""

    PERIOD_SECONDS: Final = 2.0

    @classmethod
    async def publish(cls, health: RuntimeHealth, role: Role) -> None:
        """仅表示进程和事件循环存活，订阅分区与外发确认须分别查阅业务台账。"""
        while True:
            health.report(role, RolePhase.ACTIVE)
            await asyncio.sleep(cls.PERIOD_SECONDS)


async def run_role(role: Role, serve: Callable[[], Awaitable[None]]) -> None:
    """在进程主线程执行。将首次 TERM 转为取消，让业务 finally 先归还资源。

    Supervisor 负责最终的停机期限。重复 TERM 不再打断 Kafka 关闭或投递回执保存。
    进程启动、运行或心跳异常继续传播，由 Supervisor 处理重启。
    """
    health = RuntimeHealth.from_environment()
    if not health.enabled:
        await serve()
        return

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("后台角色必须在 asyncio 任务中启动")
    stopping = False

    def stop() -> None:
        nonlocal stopping
        if not stopping:
            stopping = True
            task.cancel()

    loop.add_signal_handler(signal.SIGTERM, stop)
    try:
        health.report(role, RolePhase.STARTING)
        async with asyncio.TaskGroup() as tasks:
            heartbeat = tasks.create_task(RoleHeartbeat.publish(health, role))
            try:
                await serve()
            finally:
                heartbeat.cancel()
    except asyncio.CancelledError:
        if not stopping:
            raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        health.report(role, RolePhase.STOPPED)
