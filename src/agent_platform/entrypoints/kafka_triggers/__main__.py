"""受管理 Kafka 输入进程，启动接收与持久策略分支恢复两个循环。"""

import asyncio
import logging

from agent_platform.adapters.kafka.consumer_health import KafkaConsumerHealth
from agent_platform.adapters.kafka.managed_config import ManagedKafkaSettings
from agent_platform.adapters.kafka.managed_registry import ManagedConsumerRegistry
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.file_logging import role_logging
from agent_platform.bootstrap.runtime import DatabaseCredentialResolver
from agent_platform.entrypoints.async_role import run_role
from agent_platform.entrypoints.kafka_triggers.runner import ManagedKafkaRunner
from agent_platform.entrypoints.runtime_health import Role, RolePhase, RuntimeHealth
from agent_platform.entrypoints.worker.dispatch import attach_dispatch
from agent_platform.modules.diagnostics.logs import LogRole
from agent_platform.modules.kafka_triggers.ingress import KafkaIngressService
from agent_platform.modules.kafka_triggers.routes import KafkaRouteService
from agent_platform.modules.kafka_triggers.subscriptions import KafkaSubscriptionService
from agent_platform.shared.contracts import DomainError


async def main() -> None:
    """来源与策略从 MySQL 读取，不依赖旧 INPUT_TOPIC 或服务 token 环境变量。"""
    options = ManagedKafkaSettings()
    if not options.enabled:
        raise DomainError("KAFKA_INGRESS_DISABLED", "受管理 Kafka 输入进程未启用", 503)
    settings = Settings()
    async with role_logging(settings, LogRole.KAFKA):
        database = Database(settings)
        dispatch = attach_dispatch(database)
        health = KafkaConsumerHealth(settings.redis_url)
        registry = ManagedConsumerRegistry(
            health=health,
            catalog=KafkaSubscriptionService(database, settings),
            ingress=KafkaIngressService(database, settings),
            credentials=DatabaseCredentialResolver(database, settings),
            options=options,
            trusted_ca_dir=settings.trusted_ca_dir,
            allowed_hosts=settings.outbound_host_allowlist,
        )
        runner = ManagedKafkaRunner(
            registry=registry,
            routes=KafkaRouteService(database, settings),
            options=options,
        )
        try:
            RuntimeHealth.from_environment().report(Role.KAFKA_INGRESS, RolePhase.STARTING)
            await database.prepare()
            await run_role(Role.KAFKA_INGRESS, runner.serve)
        finally:
            await health.close()
            await dispatch.close()
            await database.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
