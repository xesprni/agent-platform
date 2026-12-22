"""同进程启动输入和 MySQL 分支恢复；持久接入确认不依赖策略是否已执行。"""

import asyncio
import logging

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
        while True:
            try:
                await self.registry.reconcile_once()
                await self.registry.poll_once()
            except Exception as error:
                code = error.code if isinstance(error, DomainError) else type(error).__name__
                logger.warning("kafka_ingress_cycle_failed code=%s", code)
            await asyncio.sleep(self.options.tick_seconds)

    async def _submit_loop(self) -> None:
        while True:
            try:
                await self.routes.tick(limit=self.options.submit_batch_size)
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
