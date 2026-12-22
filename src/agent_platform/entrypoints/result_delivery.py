"""结果投递进程入口：python -m agent_platform.entrypoints.result_delivery。"""

import asyncio
import logging

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.async_role import run_role
from agent_platform.entrypoints.runtime_health import Role
from agent_platform.modules.deliveries.service import DeliveryService
from agent_platform.modules.deliveries.worker import DeliveryWorker, DeliveryWorkerSettings


async def serve() -> None:
    """单循环复用连接，宿主取消后关闭池；数据库错误不丢失权威待处理事实。"""
    settings, options = Settings(), DeliveryWorkerSettings()
    database = Database(settings)
    runtime = Runtime(database, settings)
    worker = DeliveryWorker(DeliveryService(database), runtime.pools, settings=options)
    try:
        while True:
            try:
                for _ in range(options.batch_size):
                    if not await worker.once():
                        break
            except Exception:
                logging.getLogger(__name__).error("result.delivery.tick_failed")
            await asyncio.sleep(options.tick_seconds)
    finally:
        await runtime.close()
        await database.close()


if __name__ == "__main__":
    asyncio.run(run_role(Role.RESULT_DELIVERY, serve))
