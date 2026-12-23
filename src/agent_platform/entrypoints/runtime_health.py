"""单容器各角色的本地状态。每个进程原子覆盖自己的心跳，API 只读取本次启动代数。

同一内核的单调钟用于判断停顿，进程创建时间用于防止 PID 复用。状态文件不跨
Pod 共享、不参与 Beat 选主，也不包含 Broker 地址、凭据或业务数据。
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

import psutil
from pydantic import BaseModel, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Role(StrEnum):
    """由组合入口启动、需要向本地 API 报告状态的角色。"""

    WORKER = "worker"
    BEAT = "beat"
    KAFKA_INGRESS = "kafka_ingress"
    RESULT_DELIVERY = "result_delivery"


class RolePhase(StrEnum):
    """active 表示工作中，standby 表示正常候选，unavailable 表示外部依赖暂时失联。"""

    STARTING = "starting"
    ACTIVE = "active"
    STANDBY = "standby"
    UNAVAILABLE = "unavailable"
    STOPPED = "stopped"
    MISSING = "missing"
    STALE = "stale"


class CombinedRuntimeEnv:
    """启动器与各角色共享的本地状态目录和代数环境变量。"""

    DIRECTORY: Final = "AGENT_PLATFORM_COMBINED_RUNTIME_DIR"
    GENERATION: Final = "AGENT_PLATFORM_COMBINED_GENERATION"
    KAFKA_INGRESS: Final = "AGENT_PLATFORM_KAFKA_INGRESS_ENABLED"
    CONTROL_CONCURRENCY: Final = "AGENT_PLATFORM_WORKER_CONTROL_CONCURRENCY"
    DEFAULT_CONTROL_CONCURRENCY: Final = 1
    CONTAINER_MODULE: Final = "agent_platform.entrypoints.container_start"
    RESULT_DELIVERY: Final = "AGENT_PLATFORM_DELIVERY_ENABLED"


class CombinedRoleSettings(BaseSettings):
    """组合入口默认启动接入和投递，显式拆出的角色同时从本机探针中移除。"""

    kafka_ingress_enabled: bool = Field(
        default=True, validation_alias=CombinedRuntimeEnv.KAFKA_INGRESS
    )
    delivery_enabled: bool = Field(
        default=True, validation_alias=CombinedRuntimeEnv.RESULT_DELIVERY
    )

    @property
    def roles(self) -> tuple[Role, ...]:
        """只等待 Supervisor 实际配置为自动启动的后台角色。"""
        roles = [Role.WORKER, Role.BEAT]
        if self.kafka_ingress_enabled:
            roles.append(Role.KAFKA_INGRESS)
        if self.delivery_enabled:
            roles.append(Role.RESULT_DELIVERY)
        return tuple(roles)


class CombinedHealthSettings(CombinedRoleSettings):
    """组合模式由启动器注入唯一代数；独立命令默认不要求同一 Pod 内存在其它角色。"""

    model_config = SettingsConfigDict(env_prefix="AGENT_PLATFORM_COMBINED_", extra="ignore")
    split_workers: bool = False
    worker_queue: str = ""
    generation: str = ""
    runtime_dir: Path = Path("/tmp/agent-platform-runtime")
    heartbeat_timeout_seconds: float = Field(default=30, ge=10, le=300)
    startup_grace_seconds: float = Field(default=300, ge=1, le=7200)
    database_timeout_seconds: float = Field(default=3, gt=0, le=30)


class Heartbeat(BaseModel):
    """固定大小的本地进程回执，单调钟的单位是秒。"""

    generation: str
    pid: int = Field(gt=0)
    process_birth: float
    observed_at: float
    phase: RolePhase


class WorkerLoad(BaseModel):
    """本副本消费循环采样时已开始执行的任务数，以及当时执行池提供的并发槽位。"""

    active_tasks: int = Field(ge=0)
    pool_slots: int | None = Field(default=None, ge=0)


class BeatActivity(BaseModel):
    """调度器实际使用的 tick 周期、租约时长，以及本进程最后一次确认入队的时间。"""

    tick_interval_seconds: float = Field(gt=0, allow_inf_nan=False)
    lease_seconds: float = Field(gt=0, allow_inf_nan=False)
    last_published_at: datetime | None = None


class RoleObservation(BaseModel):
    """本代副本的角色观察；旧心跳缺少工作负载，过期心跳保留上次回执距今秒数。"""

    phase: RolePhase
    heartbeat_age_seconds: int | None = Field(default=None, ge=0)
    worker: WorkerLoad | None = None
    beat: BeatActivity | None = None


class SampledHeartbeat(Heartbeat):
    """心跳的可选观测部分；向前兼容同目录中升级前的进程回执。"""

    worker: WorkerLoad | None = None
    beat: BeatActivity | None = None


class RuntimeHealth:
    """读写本机角色回执；健康探针不广播 Celery ping，也不探测其它 Pod。"""

    MAX_RECORD_BYTES: Final = 1024
    INACTIVE_PROCESS_STATES: Final = frozenset(
        (
            psutil.STATUS_DEAD,
            psutil.STATUS_ZOMBIE,
            psutil.STATUS_STOPPED,
            psutil.STATUS_TRACING_STOP,
        )
    )

    def __init__(self, settings: CombinedHealthSettings) -> None:
        self.settings = settings

    @classmethod
    def from_environment(cls) -> RuntimeHealth:
        """只读取启动环境。独立角色没有启动代数，不读写本机心跳。"""
        return cls(CombinedHealthSettings())

    @property
    def enabled(self) -> bool:
        return bool(self.settings.generation)

    def report(
        self,
        role: Role,
        phase: RolePhase,
        *,
        worker: WorkerLoad | None = None,
        beat: BeatActivity | None = None,
    ) -> None:
        """在角色所属的主进程调用；同一角色串行写入，原子替换避免读到半条回执。"""
        if not self.enabled:
            return
        process = psutil.Process()
        heartbeat = SampledHeartbeat(
            generation=self.settings.generation,
            pid=process.pid,
            process_birth=process.create_time(),
            observed_at=time.monotonic(),
            phase=phase,
            worker=worker,
            beat=beat,
        )
        name = str(role)
        if role == Role.WORKER and self.settings.split_workers:
            name += "_" + self.settings.worker_queue
        path = self.settings.runtime_dir / f"{name}.json"
        temporary = path.with_suffix(f".{process.pid}.tmp")
        temporary.write_text(heartbeat.model_dump_json(exclude_none=True), encoding="utf-8")
        os.replace(temporary, path)

    def observe(self) -> dict[Role, RolePhase]:
        """返回当前容器各角色状态；不存在、损坏、上一代或已经退出的回执不算健康。"""
        return {role: sample.phase for role, sample in self.observations().items()}

    def observations(self) -> dict[Role, RoleObservation]:
        """一次读取每个回执，状态和明细来自同一份原子快照；独立部署返回空映射。"""
        if not self.enabled:
            return {}
        return {role: self._observe_role(role) for role in self.settings.roles}

    def _observe_role(self, role: Role) -> RoleObservation:
        if role != Role.WORKER or not self.settings.split_workers:
            return self._sample(role, str(role))
        samples = [self._sample(role, f"worker_{queue}") for queue in ("control", "rule", "agent")]
        # 启动中的队列不能遮蔽另一队列的进程退出或心跳丢失。
        for sample in samples:
            if sample.phase in (RolePhase.MISSING, RolePhase.STOPPED, RolePhase.STALE):
                return sample
        for sample in samples:
            if sample.phase != RolePhase.ACTIVE:
                return sample
        loads = [sample.worker for sample in samples if sample.worker is not None]
        if len(loads) != len(samples):
            return RoleObservation(phase=RolePhase.ACTIVE)
        return RoleObservation(phase=RolePhase.ACTIVE, worker=WorkerLoad(
            active_tasks=sum(load.active_tasks for load in loads),
            pool_slots=(sum(load.pool_slots or 0 for load in loads)
                        if all(load.pool_slots is not None for load in loads) else None),
        ))

    def _sample(self, role: Role, name: str) -> RoleObservation:
        try:
            with (self.settings.runtime_dir / f"{name}.json").open("rb") as source:
                data = source.read(self.MAX_RECORD_BYTES + 1)
            if len(data) > self.MAX_RECORD_BYTES:
                return RoleObservation(phase=RolePhase.MISSING)
            try:
                record = SampledHeartbeat.model_validate_json(data)
            except ValidationError:
                # 扩展指标损坏时仍按原始心跳核验存活，避免纯展示字段影响探针。
                record = SampledHeartbeat.model_validate(
                    Heartbeat.model_validate_json(data).model_dump()
                )
            if record.generation != self.settings.generation:
                return RoleObservation(phase=RolePhase.MISSING)
            process = psutil.Process(record.pid)
            if (
                process.create_time() != record.process_birth
                or process.status() in self.INACTIVE_PROCESS_STATES
            ):
                return RoleObservation(phase=RolePhase.STOPPED)
        except (OSError, ValidationError, psutil.Error):
            return RoleObservation(phase=RolePhase.MISSING)
        age = time.monotonic() - record.observed_at
        if not math.isfinite(age) or age < 0:
            return RoleObservation(phase=RolePhase.STALE)
        # 初次迁移或长连接重试可能超过心跳窗口。PID、启动代数和进程生日仍须匹配，
        # 仅保留 STARTING 供存活探针使用，就绪探针继续拒绝尚未可用的角色。
        timeout = (
            self.settings.startup_grace_seconds
            if record.phase == RolePhase.STARTING
            else self.settings.heartbeat_timeout_seconds
        )
        if age > timeout and not (role == Role.WORKER and record.phase == RolePhase.UNAVAILABLE):
            return RoleObservation(phase=RolePhase.STALE, heartbeat_age_seconds=int(age))
        return RoleObservation(
            phase=record.phase,
            heartbeat_age_seconds=int(age),
            worker=record.worker
            if role == Role.WORKER and record.phase == RolePhase.ACTIVE
            else None,
            beat=record.beat if role == Role.BEAT else None,
        )


@dataclass(frozen=True)
class ProbeResult:
    """探针成功状态及响应字段，独立 API 的成功响应保持原契约。"""

    healthy: bool
    body: dict[str, str]


def probe_roles(health: RuntimeHealth, *, readiness: bool) -> ProbeResult:
    """就绪要求组合容器各启用角色正常；独立 API 不因缺少本地 Worker 失败。

    独立 API 没有组合启动器注入的代数，也就没有本地角色心跳可以检查。此时
    角色探针只表示“没有角色约束”，数据库、Redis 等外部依赖仍由 API 探针
    单独验证。
    """
    roles = health.observe()
    if readiness:
        healthy = not health.enabled or all(
            phase == RolePhase.ACTIVE or (role == Role.BEAT and phase == RolePhase.STANDBY)
            for role, phase in roles.items()
        )
    else:
        healthy = all(
            phase not in (RolePhase.MISSING, RolePhase.STOPPED, RolePhase.STALE)
            for phase in roles.values()
        )
    success = "ready" if readiness else "ok"
    body = {role.value: phase.value for role, phase in roles.items()}
    body["status"] = success if healthy else "unavailable"
    return ProbeResult(healthy, body)
