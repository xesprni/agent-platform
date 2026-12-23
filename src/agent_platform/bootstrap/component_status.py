"""管理台的部署组件诊断。读取本副本进程、共享依赖和 SDK 结构，唯一写操作为受控的 SDK 初始化。"""

import asyncio
from datetime import UTC, datetime
from enum import StrEnum
from time import perf_counter
from typing import Final

from pydantic import BaseModel, Field
from sqlalchemy import literal, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_platform.adapters.broker_probe import BrokerNodeMetrics, BrokerProbe, QueueDepth
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, DatabasePoolMetrics
from agent_platform.bootstrap.sdk_schema import (
    SdkSchemaReport,
    SdkSchemaService,
    SdkSchemaState,
    SdkStorageMetrics,
)
from agent_platform.entrypoints.runtime_health import (
    Role,
    RoleObservation,
    RolePhase,
    RuntimeHealth,
)
from agent_platform.modules.audit.service import AuditEvent, record_audit
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.prometheus_http import ApiTraffic, HttpPrometheusMetrics


class ComponentKey(StrEnum):
    """本页覆盖 API 副本与 Agent 运行的必需组件。"""

    API = "api"
    DATABASE = "database"
    BROKER = "broker"
    WORKER = "worker"
    BEAT = "beat"
    KAFKA_INGRESS = "kafka_ingress"
    RESULT_DELIVERY = "result_delivery"
    AGENT_PERSISTENCE = "agent_persistence"


class ComponentState(StrEnum):
    """状态来自当前检查；独立部署的远端角色单独标记为无法观测。"""

    READY = "ready"
    STANDBY = "standby"
    STARTING = "starting"
    UNAVAILABLE = "unavailable"
    UNOBSERVED = "unobserved"
    NEEDS_INITIALIZATION = "needs_initialization"
    INCONSISTENT = "inconsistent"


class SystemComponentStatus(BaseModel):
    """单个组件的观测和操作能力；latency_ms 是成功的数据库/Broker 探针耗时。"""

    key: ComponentKey
    state: ComponentState
    detail: str
    missing_tables: list[str] = Field(default_factory=list)
    can_initialize: bool = False
    latency_ms: int | None = Field(default=None, ge=0)


class ComponentMetrics(BaseModel):
    """同次检查中按组件归属的部署指标。拆分部署的远端进程没有本地样本。"""

    api: ApiTraffic
    database: DatabasePoolMetrics
    broker: BrokerNodeMetrics
    worker: RoleObservation | None
    beat: RoleObservation | None
    kafka_ingress: RoleObservation | None = None
    result_delivery: RoleObservation | None = None
    agent_persistence: SdkStorageMetrics


class ComponentStatusReport(BaseModel):
    """一次检查的结果；checked_at 是带 UTC 时区的完成时间。"""

    checked_at: datetime
    components: list[SystemComponentStatus]
    queues: list[QueueDepth]
    metrics: ComponentMetrics | None = None


_ROLE_DETAIL: Final = {
    RolePhase.ACTIVE: (ComponentState.READY, "本副本进程正在工作。"),
    RolePhase.STANDBY: (ComponentState.STANDBY, "本副本 Beat 正常待命，由持有租约的副本调度。"),
    RolePhase.STARTING: (ComponentState.STARTING, "本副本进程正在启动。"),
    RolePhase.UNAVAILABLE: (ComponentState.UNAVAILABLE, "本副本进程暂时无法连接依赖。"),
    RolePhase.STOPPED: (ComponentState.UNAVAILABLE, "本副本进程已停止。"),
    RolePhase.MISSING: (ComponentState.UNAVAILABLE, "尚未收到本副本进程的有效心跳。"),
    RolePhase.STALE: (ComponentState.UNAVAILABLE, "本副本进程心跳已过期。"),
}


class ComponentMonitor:
    """按 API 进程持有诊断资源；数据库、Broker 的诊断失败分别报告，GET 始终只读。"""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        roles: RuntimeHealth,
        http_metrics: HttpPrometheusMetrics,
    ) -> None:
        self.database = database
        self.settings = settings
        self.roles = roles
        self.http_metrics = http_metrics
        self.sdk = SdkSchemaService(
            database.engine, statement_timeout=settings.database_migration_statement_timeout_seconds
        )
        self._broker = BrokerProbe(settings.redis_url, roles.settings.database_timeout_seconds)

    async def close(self) -> None:
        """随 API 生命周期关闭专用的有界诊断连接池。"""
        await self._broker.close()

    async def broker_ready(self) -> bool:
        """使用当前 API 副本复用的 Broker 探针确认 Redis 入口实际响应。"""
        return await self._broker.ping_ms() is not None

    async def _broker_status(self) -> SystemComponentStatus:
        latency_ms = await self._broker.ping_ms()
        ready = latency_ms is not None
        return SystemComponentStatus(
            key=ComponentKey.BROKER,
            state=ComponentState.READY if ready else ComponentState.UNAVAILABLE,
            detail="消息队列入口已响应 PING。" if ready else "消息队列入口未响应，请检查连接配置。",
            latency_ms=latency_ms,
        )

    async def _database_status(self) -> SystemComponentStatus:
        started = perf_counter()
        try:
            async with (
                asyncio.timeout(self.roles.settings.database_timeout_seconds),
                self.database.sessions() as session,
            ):
                await session.execute(select(literal(1)))
        except (OSError, TimeoutError, SQLAlchemyError):
            return SystemComponentStatus(
                key=ComponentKey.DATABASE,
                state=ComponentState.UNAVAILABLE,
                detail="应用数据库未响应。",
            )
        return SystemComponentStatus(
            key=ComponentKey.DATABASE,
            state=ComponentState.READY,
            detail="应用数据库已响应只读查询。",
            latency_ms=round((perf_counter() - started) * 1000),
        )

    def _sdk_status(self, report: SdkSchemaReport, actor: Actor) -> SystemComponentStatus:
        return SystemComponentStatus(
            key=ComponentKey.AGENT_PERSISTENCE,
            state=ComponentState(report.state.value),
            detail=report.detail,
            missing_tables=list(report.missing_tables),
            can_initialize=(
                report.state == SdkSchemaState.NEEDS_INITIALIZATION
                and Permission.SECURITY_MANAGE in actor.permissions
                and actor.tenant_id == self.settings.bootstrap_tenant_id
            ),
        )

    async def _broker_metrics(
        self, deployment_access: bool
    ) -> tuple[list[QueueDepth], BrokerNodeMetrics | None]:
        """共享负载可能包含其他租户的活动，读取前先判断部署归属。"""
        if not deployment_access:
            return self._broker.unknown_queues(), None
        queues, node = await asyncio.gather(self._broker.queues(), self._broker.node_metrics())
        return queues, node

    async def inspect(self, actor: Actor) -> ComponentStatusReport:
        """进程状态代表本副本，跨租户共享负载与本机详细指标仅对部署所属租户开放。"""
        actor.require(Permission.SECURITY_READ)
        database, broker, observations, (queues, node) = await asyncio.gather(
            self._database_status(),
            self._broker_status(),
            asyncio.to_thread(self.roles.observations),
            self._broker_metrics(actor.tenant_id == self.settings.bootstrap_tenant_id),
        )
        components = [
            SystemComponentStatus(
                key=ComponentKey.API, state=ComponentState.READY, detail="当前 API 副本已响应请求。"
            ),
            database,
            broker,
        ]
        for role in self.roles.settings.roles:
            observation = observations.get(role)
            phase = observation.phase if observation is not None else None
            state, detail = (
                _ROLE_DETAIL[phase]
                if phase is not None
                else (ComponentState.UNOBSERVED, "当前 API 为独立部署，无法从此副本检查远端进程。")
            )
            if role == Role.WORKER and phase == RolePhase.STANDBY:
                state, detail = ComponentState.UNAVAILABLE, "本副本 Worker 尚未开始消费任务。"
            if role == Role.BEAT and phase == RolePhase.ACTIVE:
                detail = "本副本 Beat 持有调度租约，负责投递周期任务。"
            if role == Role.KAFKA_INGRESS and phase == RolePhase.ACTIVE:
                detail = "接入进程已运行。请在共享订阅和 Kafka 消息中核对分区和接收记录。"
            if role == Role.RESULT_DELIVERY and phase == RolePhase.ACTIVE:
                detail = "投递进程已运行。请在结果投递中核对各目标的回执。"
            components.append(
                SystemComponentStatus(key=ComponentKey(role.value), state=state, detail=detail)
            )
        sdk = (
            await self.sdk.inspect()
            if database.state == ComponentState.READY
            else SdkSchemaReport(
                SdkSchemaState.UNAVAILABLE, "应用数据库不可达，无法核对 Agent 状态表。"
            )
        )
        components.append(self._sdk_status(sdk, actor))
        metrics = None
        if node is not None:
            metrics = ComponentMetrics(
                api=self.http_metrics.snapshot(),
                database=self.database.pool_metrics(),
                broker=node,
                worker=observations.get(Role.WORKER),
                beat=observations.get(Role.BEAT),
                kafka_ingress=observations.get(Role.KAFKA_INGRESS),
                result_delivery=observations.get(Role.RESULT_DELIVERY),
                agent_persistence=sdk.metrics,
            )
        return ComponentStatusReport(
            checked_at=datetime.now(UTC), components=components, queues=queues, metrics=metrics
        )

    async def initialize_sdk(self, actor: Actor, session: AsyncSession) -> SystemComponentStatus:
        """记录请求后释放业务事务；SDK 持锁初始化并核验，之后独立写入完成审计。"""
        actor.require(Permission.SECURITY_MANAGE)
        if actor.tenant_id != self.settings.bootstrap_tenant_id:
            raise DomainError("FORBIDDEN", "仅部署所属租户的管理员可初始化共享组件", 403)
        record_audit(
            session,
            actor,
            AuditEvent(
                action="security.agent_persistence.initialization_requested",
                resource_id=ComponentKey.AGENT_PERSISTENCE,
            ),
        )
        await session.commit()
        report = await self.sdk.initialize()
        record_audit(
            session,
            actor,
            AuditEvent(
                action="security.agent_persistence.initialization_completed",
                resource_id=ComponentKey.AGENT_PERSISTENCE,
            ),
        )
        await session.commit()
        return self._sdk_status(report, actor)
