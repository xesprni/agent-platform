"""单容器探针区分故障角色、消费者连接退避、备用调度器与旧进程回执。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from agent_platform.api.health.router import router
from agent_platform.entrypoints.async_role import run_role
from agent_platform.entrypoints.runtime_health import (
    CombinedHealthSettings,
    Role,
    RolePhase,
    RuntimeHealth,
    WorkerLoad,
    probe_roles,
)
from agent_platform.entrypoints.worker.consumer_health import ConsumerHeartbeat


@pytest.fixture
def health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RuntimeHealth:
    monkeypatch.delenv("AGENT_PLATFORM_KAFKA_INGRESS_ENABLED", raising=False)
    monkeypatch.delenv("AGENT_PLATFORM_DELIVERY_ENABLED", raising=False)
    return RuntimeHealth(CombinedHealthSettings(runtime_dir=tmp_path, generation="pod-generation"))


def update_record(health: RuntimeHealth, role: Role, **changes: object) -> None:
    path = health.settings.runtime_dir / f"{role}.json"
    record = json.loads(path.read_text())
    record.update(changes)
    path.write_text(json.dumps(record))


@pytest.mark.parametrize("phase", (RolePhase.ACTIVE, RolePhase.STANDBY))
async def test_aggregate_http_probes_require_local_roles_and_database(
    health: RuntimeHealth, phase: RolePhase
) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.role_health = health
    app.state.database = MagicMock()
    app.state.check_schema_dependency = AsyncMock()
    # schema/auth 在应用生命周期启动时只校验一次。就绪探针仅读取结果，不重复
    # 反射全库或读取密钥文件。
    app.state.schema_ready = True
    app.state.auth_ready = True
    app.state.redis_probe = AsyncMock(return_value=True)
    session = AsyncMock()
    app.state.database.sessions.return_value.__aenter__.return_value = session
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/health/live")).status_code == 503
        health.report(Role.WORKER, RolePhase.ACTIVE)
        health.report(Role.BEAT, phase)
        assert (await client.get("/health/ready")).status_code == 503
        health.report(Role.KAFKA_INGRESS, RolePhase.ACTIVE)
        assert (await client.get("/health/live")).status_code == 503
        health.report(Role.RESULT_DELIVERY, RolePhase.ACTIVE)
        live = await client.get("/health/live")
        assert live.status_code == 200
        assert live.json() == {
            "status": "ok",
            "worker": "active",
            "beat": phase,
            "kafka_ingress": "active",
            "result_delivery": "active",
        }
        assert (await client.get("/health/ready")).status_code == 200
        # 先前角色未就绪的请求也会执行依赖探测，保证响应中的每个字段都来自真实
        # 观测。
        assert session.execute.await_count == 2
        app.state.check_schema_dependency.assert_not_awaited()
        session.execute.side_effect = OperationalError("probe", (), ConnectionError())
        response = await client.get("/health/ready")
        assert response.status_code == 503 and response.json()["database"] == "unavailable"
        assert (await client.get("/health/live")).status_code == 200

        session.execute.side_effect = None
        app.state.schema_ready = False
        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["database"] == "ready"
        assert response.json()["schema"] == "unavailable"
        assert response.json()["auth"] == "ready"
        assert response.json()["redis"] == "ready"

        app.state.schema_ready = True
        app.state.redis_probe.return_value = False
        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["redis"] == "unavailable"


def test_standalone_and_broker_outage_do_not_fail_liveness(health: RuntimeHealth) -> None:
    standalone = RuntimeHealth(CombinedHealthSettings(generation=""))
    assert probe_roles(standalone, readiness=False).body == {"status": "ok"}
    assert probe_roles(standalone, readiness=True).body == {"status": "ready"}
    health.report(Role.WORKER, RolePhase.UNAVAILABLE)
    health.report(Role.BEAT, RolePhase.UNAVAILABLE)
    health.report(Role.KAFKA_INGRESS, RolePhase.ACTIVE)
    health.report(Role.RESULT_DELIVERY, RolePhase.ACTIVE)
    update_record(health, Role.WORKER, observed_at=0.0)
    assert probe_roles(health, readiness=False).healthy
    assert not probe_roles(health, readiness=True).healthy


async def test_standalone_api_ready_does_not_require_worker() -> None:
    """独立 API 只验证自身依赖，不把缺少组合 Worker 当作故障。"""
    app = FastAPI()
    app.include_router(router)
    app.state.role_health = RuntimeHealth(CombinedHealthSettings(generation=""))
    app.state.schema_ready = True
    app.state.auth_ready = True
    app.state.redis_probe = AsyncMock(return_value=True)
    app.state.database = MagicMock()
    session = AsyncMock()
    app.state.database.sessions.return_value.__aenter__.return_value = session
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "ready",
        "redis": "ready",
        "schema": "ready",
        "auth": "ready",
    }


@pytest.mark.parametrize("role", [Role.KAFKA_INGRESS, Role.RESULT_DELIVERY])
def test_stalled_background_loop_fails_both_probes(health: RuntimeHealth, role: Role) -> None:
    for current in Role:
        health.report(current, RolePhase.ACTIVE)
    update_record(health, role, observed_at=0.0)
    assert health.observe()[role] == RolePhase.STALE
    assert not probe_roles(health, readiness=False).healthy
    assert not probe_roles(health, readiness=True).healthy


def test_disabled_background_roles_do_not_block_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_KAFKA_INGRESS_ENABLED", "false")
    monkeypatch.setenv("AGENT_PLATFORM_DELIVERY_ENABLED", "false")
    health = RuntimeHealth(CombinedHealthSettings(runtime_dir=tmp_path, generation="combined"))
    health.report(Role.WORKER, RolePhase.ACTIVE)
    health.report(Role.BEAT, RolePhase.STANDBY)
    assert probe_roles(health, readiness=True).body == {
        "status": "ready",
        "worker": "active",
        "beat": "standby",
    }


async def test_standalone_service_keeps_its_startup_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """独立模式仍由原有入口检查开关，不注入组合容器的默认值或吞掉启动异常。"""
    monkeypatch.delenv("AGENT_PLATFORM_COMBINED_GENERATION", raising=False)
    monkeypatch.setenv("AGENT_PLATFORM_KAFKA_INGRESS_ENABLED", "false")
    from agent_platform.entrypoints.kafka_triggers.__main__ import main
    from agent_platform.shared.contracts import DomainError

    with pytest.raises(DomainError) as error:
        await run_role(Role.KAFKA_INGRESS, main)
    assert error.value.code == "KAFKA_INGRESS_DISABLED"


@pytest.mark.parametrize(
    ("changes", "observed"),
    (
        ({"observed_at": 0.0}, RolePhase.STALE),
        ({"generation": "previous-pod"}, RolePhase.MISSING),
        ({"pid": 0}, RolePhase.MISSING),
        ({"process_birth": 0.0}, RolePhase.STOPPED),
        ({"phase": "invalid"}, RolePhase.MISSING),
    ),
)
def test_corrupt_superseded_and_stalled_reports_fail_closed(
    health: RuntimeHealth, changes: dict[str, object], observed: RolePhase
) -> None:
    health.report(Role.WORKER, RolePhase.ACTIVE)
    health.report(Role.BEAT, RolePhase.STANDBY)
    health.report(Role.KAFKA_INGRESS, RolePhase.ACTIVE)
    health.report(Role.RESULT_DELIVERY, RolePhase.ACTIVE)
    update_record(health, Role.WORKER, **changes)
    assert health.observe()[Role.WORKER] == observed
    assert not probe_roles(health, readiness=True).healthy
    assert not probe_roles(health, readiness=False).healthy


def test_worker_reconnect_discards_callbacks_from_previous_consumer(
    health: RuntimeHealth, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RuntimeHealth, "from_environment", lambda: health)
    parent = MagicMock()
    parent.pool.num_processes = 3
    monkeypatch.setattr("celery.worker.state.active_requests", {object(), object()})
    step = ConsumerHeartbeat(parent)
    step.start(parent)
    first_callback, *first_args = parent.call_soon.call_args.args
    assert health.observe()[Role.WORKER] == RolePhase.MISSING
    first_callback(*first_args)
    assert health.observe()[Role.WORKER] == RolePhase.ACTIVE
    assert health.observations()[Role.WORKER].worker == WorkerLoad(active_tasks=2, pool_slots=3)
    step.stop(parent)
    parent.timer.call_after.return_value.cancel.assert_called_once()
    step.start(parent)
    first_callback(*first_args)
    assert health.observe()[Role.WORKER] == RolePhase.UNAVAILABLE
    new_callback, *new_args = parent.call_soon.call_args.args
    new_callback(*new_args)
    assert health.observe()[Role.WORKER] == RolePhase.ACTIVE


def test_worker_telemetry_degrades_independently_from_original_health(health: RuntimeHealth):
    health.report(Role.WORKER, RolePhase.ACTIVE)
    old = health.observations()[Role.WORKER]
    assert old.phase == RolePhase.ACTIVE and old.worker is None and old.heartbeat_age_seconds == 0
    update_record(health, Role.WORKER, worker={"active_tasks": -1})
    assert health.observations()[Role.WORKER] == old
    health.report(Role.WORKER, RolePhase.ACTIVE, worker=WorkerLoad(active_tasks=2, pool_slots=4))
    update_record(health, Role.WORKER, observed_at=0.0)
    stale = health.observations()[Role.WORKER]
    assert stale.phase == RolePhase.STALE and stale.worker is None
    assert stale.heartbeat_age_seconds > health.settings.heartbeat_timeout_seconds
    update_record(health, Role.WORKER, generation="other-generation")
    missing = health.observations()[Role.WORKER]
    assert missing.phase == RolePhase.MISSING and missing.heartbeat_age_seconds is None


@pytest.mark.parametrize("role", list(Role))
async def test_slow_start_is_live_only_while_process_identity_matches(health, role):
    import time

    for active in Role:
        health.report(active, RolePhase.ACTIVE)
    health.report(role, RolePhase.STARTING)
    update_record(health, role, observed_at=time.monotonic() - 90)
    assert probe_roles(health, readiness=False).healthy
    assert not probe_roles(health, readiness=True).healthy
    assert health.settings.startup_grace_seconds == 300
    update_record(health, role, observed_at=time.monotonic() - 301)
    assert health.observe()[role] == RolePhase.STALE
    assert not probe_roles(health, readiness=False).healthy
    assert not probe_roles(health, readiness=True).healthy
    update_record(health, role, observed_at=time.monotonic(), process_birth=0.0)
    assert not probe_roles(health, readiness=False).healthy
    health.report(role, RolePhase.ACTIVE)
    assert probe_roles(health, readiness=True).healthy


def test_starting_queue_does_not_hide_a_missing_worker(health):
    split = RuntimeHealth(
        health.settings.model_copy(update={"split_workers": True, "worker_queue": "control"})
    )
    split.report(Role.WORKER, RolePhase.STARTING)
    assert split.observe()[Role.WORKER] == RolePhase.MISSING
