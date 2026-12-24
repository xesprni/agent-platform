"""API/Worker 共用的外部依赖装配；进程在自己的事件循环中创建并关闭。"""

import asyncio

import httpx

from agent_platform.adapters.agent_cli.runtime import CliRuntime
from agent_platform.adapters.agent_runtime.grafana import GrafanaMCPClient
from agent_platform.adapters.agent_runtime.notifications import AgentNotifications
from agent_platform.adapters.agent_runtime.persistence import AgentPersistenceFactory
from agent_platform.adapters.connectors.base import ConnectorRegistry
from agent_platform.adapters.connectors.clickhouse import ClickHouseConnector
from agent_platform.adapters.connectors.http import HTTPConnector
from agent_platform.adapters.connectors.sql import DorisConnector, SQLConnector
from agent_platform.adapters.knowledge.openviking import OpenViking
from agent_platform.adapters.policy_llm.model import HttpModelTransport
from agent_platform.adapters.pools.registry import Credential, DefaultPoolFactory, PoolRegistry
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.applications.execution import ApplicationExecutionGuard
from agent_platform.modules.connections.service import ConnectionService
from agent_platform.modules.deliveries.access import DeliveryLeaseContext, DeliveryLeaseGuard
from agent_platform.modules.policies.llm.execution import PolicyLlmExecution
from agent_platform.modules.policies.schemas import ConnectionSnapshot
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import ExecutionContext
from agent_platform.shared.observability.contracts import MetricName, MetricsOptions, ProcessRole
from agent_platform.shared.observability.emitter import MetricsEmitter
from agent_platform.shared.observability.registry import ProcessMetrics


class PoolLeaseGuard:
    """分别复核在线取数身份与终态投递领取令牌，不能仅凭 workload 切换授权。"""

    def __init__(self, database: Database) -> None:
        self.execution = ApplicationExecutionGuard(database)
        self.delivery = DeliveryLeaseGuard(database)

    async def check(self, context: ExecutionContext, connection: ConnectionSnapshot) -> None:
        if isinstance(context, DeliveryLeaseContext):
            await self.delivery.check(context, connection)
            await self.execution.check_delivery(context)
        else:
            await self.execution.check(context)


class DatabaseCredentialResolver:
    """所有池借用重新验证登记连接与租户，秘密不进入 graph 或日志。"""

    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    async def resolve(
        self, connection: ConnectionSnapshot, context: ExecutionContext
    ) -> Credential:
        """解析服务端有效凭据，generation 用于池轮换隔离。"""
        guard = PoolLeaseGuard(self.database)
        async with self.database.sessions() as session:
            if isinstance(context, DeliveryLeaseContext):
                await guard.delivery.check_in_session(session, context, connection)
            await guard.execution.check_in_session(
                session, context, sending_result=isinstance(context, DeliveryLeaseContext)
            )
            value, generation = await ConnectionService(session, self.settings).resolve_credentials(
                connection, context.tenant_id
            )
        return Credential(
            generation=str(generation),
            username=value.username or None,
            password=value.password or None,
            headers=value.headers,
        )


class Runtime:
    """明确拥有业务池以外的数据源池和 Runner。"""

    def __init__(
        self, database: Database, settings: Settings, *, role: ProcessRole = ProcessRole.EMBEDDED
    ) -> None:
        self.database, self.settings = database, settings
        self.openviking = OpenViking(settings)
        self.cli = CliRuntime(settings.agent_cli)
        self.notifications = AgentNotifications(settings)
        if role == ProcessRole.WORKER:
            database.agent_publisher = self.notifications.publish
        self._workflow_persistence: AgentPersistenceFactory | None = None
        self._workflow_persistence_lock = asyncio.Lock()
        self.metrics = ProcessMetrics(
            role=role,
            instrumented=frozenset(
                {
                    MetricName.RUN_FIRST_QUEUE_SECONDS,
                    MetricName.RUN_READY_WAIT_SECONDS,
                    MetricName.RUN_END_TO_END_SECONDS,
                    MetricName.RUN_TERMINALS,
                    MetricName.FIELD_QUALITY,
                    *(
                        {
                            MetricName.CHECKPOINT_CALLS,
                            MetricName.CHECKPOINT_SECONDS,
                            MetricName.TOOL_CALLS,
                            MetricName.TOOL_SECONDS,
                        }
                        if role == ProcessRole.WORKER
                        else set()
                    ),
                    *(
                        {
                            MetricName.READY_UNCLAIMED_SAMPLE,
                            MetricName.NEVER_DISPATCHED_SAMPLE,
                            MetricName.REDISPATCH_DUE_SAMPLE,
                            MetricName.QUEUE_SAMPLE_TRUNCATED,
                            MetricName.DISPATCH_SELECTED,
                            MetricName.BROKER_SEND_CALLS,
                            MetricName.BROKER_SEND_SECONDS,
                        }
                        if role in {ProcessRole.WORKER, ProcessRole.CONTROL}
                        else set()
                    ),
                    MetricName.NODE_QUALITY,
                    MetricName.NODE_SECONDS,
                    MetricName.SOURCE_CALLS,
                    MetricName.SOURCE_SECONDS,
                    MetricName.POOL_WAIT_SECONDS,
                    *(
                        {MetricName.PUBLICATION_CONFLICTS}
                        if role in {ProcessRole.API, ProcessRole.MCP, ProcessRole.WORKER}
                        else set()
                    ),
                }
            ),
            options=MetricsOptions(
                enabled=settings.metrics_enabled, max_series=settings.metrics_max_series
            ),
        )
        self._metrics_emitter = MetricsEmitter(
            self.metrics, interval_seconds=settings.metrics_interval_seconds
        )
        self.pools = PoolRegistry(
            DatabaseCredentialResolver(database, settings),
            factory=DefaultPoolFactory(settings.trusted_ca_dir, settings.outbound_host_allowlist),
            metrics=self.metrics,
            authorization=PoolLeaseGuard(database),
        )
        self.connectors = ConnectorRegistry(
            {
                "sql": SQLConnector(self.pools),
                "postgresql": SQLConnector(self.pools),
                "sqlserver": SQLConnector(self.pools),
                "starrocks": SQLConnector(self.pools),
                "clickhouse": ClickHouseConnector(self.pools),
                "doris": DorisConnector(self.pools),
                "http": HTTPConnector(self.pools),
            }
        )
        self.grafana_mcp = GrafanaMCPClient(settings)
        self.model_client = httpx.AsyncClient(follow_redirects=False, trust_env=False, limits=httpx.Limits(
            max_connections=settings.policy_llm_max_concurrency, max_keepalive_connections=settings.policy_llm_max_concurrency))
        self.policy_llm = PolicyLlmExecution(database, settings, self, HttpModelTransport(self.model_client, allowed_hosts=tuple(settings.outbound_host_allowlist)))
        from agent_platform.modules.workflows.execution import WorkflowExecution
        self.workflow = WorkflowExecution(self)
        self.policy_runner = PolicyRunner(
            connectors=self.connectors, metrics=self.metrics, llm_executor=self.policy_llm, workflow_executor=self.workflow
        )

    def start_metrics(self) -> None:
        """宿主在自己的事件循环内启动；显式构造的测试Runtime可只读snapshot。"""
        self._metrics_emitter.start()

    async def workflow_agent_persistence(self) -> AgentPersistenceFactory:
        """Workflow 中真实 Agent 的进程级持久化适配器，按需创建且不重复开池。"""
        from agent_platform.adapters.agent_runtime.persistence import (
            AgentPersistenceFactory,
            PersistenceOptions,
        )
        async with self._workflow_persistence_lock:
            if self._workflow_persistence is None:
                candidate = AgentPersistenceFactory(PersistenceOptions.from_settings(self.settings), metrics=self.metrics)
                await candidate.open()
                self._workflow_persistence = candidate
            return self._workflow_persistence

    async def close(self) -> None:
        """等待宿主排空任务后关闭数据源池，最后输出该进程的部分观测。"""
        try:
            await self.openviking.close()
        finally:
            await self._close_remaining()

    async def _close_remaining(self) -> None:
        """知识池关闭异常时仍继续释放其他运行资源。"""
        await self.cli.logins.close()
        await self.notifications.close()
        if self._workflow_persistence is not None:
            await self._workflow_persistence.close()
        try:
            await self.pools.close()
        finally:
            try:
                await self.grafana_mcp.close()
            finally:
                try:
                    await self.model_client.aclose()
                finally:
                    await self._metrics_emitter.close()
