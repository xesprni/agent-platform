"""同进程启动输入和 MySQL 分支恢复；持久接入确认不依赖策略是否已执行。"""

import asyncio
import logging
import time

from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_ports import RouteSubmitter
from agent_platform.adapters.kafka.managed_registry import ManagedConsumerRegistry
from agent_platform.shared.contracts import DomainError

logger = logging.getLogger(__name__)


class ManagedKafkaRunner:
    """消费和提交循环独立恢复，退出时停止新拉取并有界清理 SDK。"""

    def __init__(
        self,
        *,
        registry: ManagedConsumerRegistry,
        routes: RouteSubmitter,
        options: ManagedKafkaSettings,
    ) -> None:
        self.registry = registry
        self.routes = routes
        self.options = options

    async def _consume_loop(self) -> None:
        # 注册表的变更不能与同一消费者的分区处理并行，在批间独立按单调时钟调度。
        next_reconcile = 0.0
        while True:
            try:
                if time.monotonic() >= next_reconcile:
                    next_reconcile = time.monotonic() + self.options.reconcile_seconds
                    await self.registry.reconcile_once()
                if await self.registry.poll_once():
                    await asyncio.sleep(0)
                    continue
            except Exception as error:
                code = error.code if isinstance(error, DomainError) else type(error).__name__
                logger.warning("kafka_ingress_cycle_failed code=%s", code)
            await asyncio.sleep(self.options.tick_seconds)

    async def _submit_loop(self) -> None:
        while True:
            try:
                if await self.routes.tick(limit=self.options.submit_batch_size):
                    await asyncio.sleep(0)
                    continue
            except Exception as error:
                code = error.code if isinstance(error, DomainError) else type(error).__name__
                logger.warning("kafka_route_cycle_failed code=%s", code)
            await asyncio.sleep(self.options.tick_seconds)

    async def serve(self) -> None:
        """两个循环共同部署；MySQL 分支扫描无需存在活动 Topic，也能恢复已接收任务。"""
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._consume_loop())
                tasks.create_task(self._submit_loop())
        finally:
            await self.registry.close()
