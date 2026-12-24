"""结果投递进程入口：python -m agent_platform.entrypoints.result_delivery。"""

import asyncio
import logging

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.file_logging import role_logging
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.async_role import run_role
from agent_platform.entrypoints.runtime_health import Role, RolePhase, RuntimeHealth
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker, DeliveryWorkerSettings
from agent_platform.modules.diagnostics.logs import LogRole


async def serve() -> None:
    """单循环复用连接，宿主取消后关闭池；数据库错误不丢失权威待处理事实。"""
    settings, options = Settings(), DeliveryWorkerSettings()
    database = Database(settings)
    async with role_logging(settings, LogRole.DELIVERY):
        runtime = Runtime(database, settings)
        worker = DeliveryWorker(DeliveryService(database), runtime.pools, settings=options)
        slots = asyncio.Semaphore(options.concurrency)

        async def consume() -> None:
            """各槽独立领取、发送和确认。空队列或故障才休眠，慢目标不阻塞其他槽。"""
            while True:
                try:
                    for _ in range(options.batch_size):
                        async with slots:
                            if not await worker.once():
                                break
                    else:
                        await asyncio.sleep(0)
                        continue
                except Exception:
                    logging.getLogger(__name__).error("result.delivery.tick_failed")
                await asyncio.sleep(options.tick_seconds)

        async def start_workers() -> None:
            async with asyncio.TaskGroup() as tasks:
                for _ in range(options.concurrency):
                    tasks.create_task(consume())

        try:
            RuntimeHealth.from_environment().report(Role.RESULT_DELIVERY, RolePhase.STARTING)
            await database.prepare()
            await run_role(Role.RESULT_DELIVERY, start_workers)
        finally:
            await runtime.close()
            await database.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(serve())
