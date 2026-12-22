"""用显式指定的一次性空库和真实 Redis，复现已有管理员而六张 SDK 表缺失的部署。"""

import os
from unittest.mock import patch

import httpx
import pytest
from cryptography.fernet import Fernet
from identity_fixtures import enroll_test_account
from pydantic import SecretStr
from sqlalchemy import select

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.component_status import ComponentKey, ComponentState
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.schema import SchemaDefaults, create_schema
from agent_platform.entrypoints.runtime_health import Role, RoleObservation, RolePhase
from agent_platform.entrypoints.signing_key_init import initialize_key
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.schemas import Actor, HumanPermissions, LoginCommand
from agent_platform.modules.identity.service import IdentityService

pytestmark = pytest.mark.integration
COMPONENTS = "/admin/riskcenter/system/components"
INITIALIZE = COMPONENTS + "/agent-persistence/initialize"
ORIGIN = "https://console.test"


async def test_existing_console_recovers_missing_sdk_through_http(tmp_path):
    target = os.environ.get("AGENT_PLATFORM_COMPONENTS_QA_EMPTY_DATABASE_URL")
    broker = os.environ.get("AGENT_PLATFORM_COMPONENTS_QA_REDIS_URL")
    if not target or not broker:
        pytest.skip("需要独占的 MySQL 空库与 Redis 实例")
    private, public = tmp_path / "private.pem", tmp_path / "public.pem"
    initialize_key(private, public)
    password = "synthetic-sdk-page-test"
    settings = Settings(
        _env_file=None,
        database_url=target,
        redis_url=broker,
        db_pool_size=1,
        db_max_overflow=0,
        bootstrap_username="operator",
        bootstrap_password=SecretStr(password),
        bootstrap_tenant_id=new_id(),
        secret_key=SecretStr("synthetic-local-secret-key-for-status"),
        credential_key=SecretStr(Fernet.generate_key().decode()),
        jwt_private_key_file=str(private),
        jwt_public_key_file=str(public),
        auth_trusted_origins=[ORIGIN],
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
    ):
        db = app.state.database
        async with db.engine.begin() as connection:
            await connection.run_sync(create_schema)
        # 模拟旧版只装好了账号。这里刻意跳过新版网页及 CLI 的 SDK 初始化。
        async with db.sessions() as session:
            await IdentityService(session, settings).bootstrap()
        setup = await client.get("/admin/riskcenter/auth/setup")
        assert setup.json()["state"] == "complete"
        assert (await client.post(INITIALIZE)).status_code == 401
        bound = await enroll_test_account(
            db,
            settings,
            LoginCommand(
                tenant_id=settings.bootstrap_tenant_id, username="operator", password=password
            ),
        )
        assert bound.response.recovery_codes
        csrf = (await client.get("/admin/riskcenter/auth/csrf")).json()["csrf_token"]
        login = await client.post(
            "/admin/riskcenter/auth/login",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            json={"username": "operator", "password": password},
        )
        assert login.status_code == 200 and login.json()["next_step"] == "mfa"
        verified = await client.post(
            "/admin/riskcenter/auth/mfa/verify",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            json={
                "challenge_token": login.json()["challenge_token"],
                "recovery_code": bound.response.recovery_codes[0],
            },
        )
        verified.raise_for_status()
        auth = {"Authorization": "Bearer " + verified.json()["access_token"]}
        legacy = await client.get(COMPONENTS, headers=auth)
        legacy_keys = {row["key"] for row in legacy.json()["components"]}
        assert legacy_keys == set(ComponentKey) - {
            ComponentKey.KAFKA_INGRESS,
            ComponentKey.RESULT_DELIVERY,
        }
        response = await client.get(COMPONENTS, headers=auth, params={"include_async_roles": True})
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        states = {component["key"]: component for component in response.json()["components"]}
        assert set(states) == set(ComponentKey)
        assert all(
            states[key]["state"] == ComponentState.READY
            for key in (
                ComponentKey.API,
                ComponentKey.DATABASE,
                ComponentKey.BROKER,
            )
        )
        assert states[ComponentKey.WORKER]["state"] == ComponentState.UNOBSERVED
        assert states[ComponentKey.KAFKA_INGRESS]["state"] == ComponentState.UNOBSERVED
        assert states[ComponentKey.RESULT_DELIVERY]["state"] == ComponentState.UNOBSERVED
        assert states[ComponentKey.DATABASE]["latency_ms"] >= 0
        assert states[ComponentKey.BROKER]["latency_ms"] >= 0
        queues = {queue["name"]: queue["pending"] for queue in response.json()["queues"]}
        assert set(queues) == {"rule", "agent", "control"}
        assert all(isinstance(depth, int) and depth >= 0 for depth in queues.values())
        metrics = response.json()["metrics"]
        assert metrics["api"]["completed_requests"] > 0
        assert metrics["api"]["server_errors"] == 0
        assert metrics["database"] == {"checked_out": 0, "idle": 1, "capacity": 1}
        assert metrics["broker"]["used_memory_bytes"] > 0
        assert metrics["broker"]["connected_clients"] >= 1
        assert metrics["worker"] is None and metrics["beat"] is None
        assert metrics["agent_persistence"] == {
            "present_tables": 0,
            "required_tables": 6,
            "checkpoint_readable": False,
            "store_readable": False,
        }
        sdk = states[ComponentKey.AGENT_PERSISTENCE]
        assert sdk["state"] == ComponentState.NEEDS_INITIALIZATION and sdk["can_initialize"]
        assert set(sdk["missing_tables"]) == SchemaDefaults.SDK_TABLES

        # 复用已认证用户真实标识，单独覆盖能力以验证权限拒绝先于 SDK 操作。
        user = verified.json()["user"]
        async with db.sessions() as session:
            current = await IdentityService(session, settings).authenticate(
                verified.json()["access_token"]
            )
        standard = Actor(
            id=user["id"],
            internal_id=current.internal_id,
            tenant_id=current.tenant_id,
            username="operator",
            permissions=HumanPermissions.STANDARD,
        )
        app.dependency_overrides[get_actor] = lambda: standard
        try:
            assert (await client.get(COMPONENTS, headers=auth)).status_code == 403
            assert (await client.post(INITIALIZE, headers=auth)).status_code == 403
        finally:
            app.dependency_overrides.pop(get_actor)

        for _ in range(2):
            repaired = await client.post(INITIALIZE, headers=auth)
            assert repaired.status_code == 200
            assert repaired.json()["state"] == ComponentState.READY
            assert not repaired.json()["can_initialize"]
        with patch.object(
            app.state.role_health,
            "observations",
            return_value={
                Role.WORKER: RoleObservation(phase=RolePhase.STALE, heartbeat_age_seconds=40),
                Role.BEAT: RoleObservation(phase=RolePhase.STANDBY, heartbeat_age_seconds=0),
            },
        ):
            report = (await client.get(COMPONENTS, headers=auth)).json()
        states = {row["key"]: row["state"] for row in report["components"]}
        assert states[ComponentKey.BEAT] == ComponentState.STANDBY
        assert states[ComponentKey.WORKER] == ComponentState.UNAVAILABLE
        assert states[ComponentKey.AGENT_PERSISTENCE] == ComponentState.READY
        assert report["metrics"]["worker"]["heartbeat_age_seconds"] == 40
        assert report["metrics"]["beat"]["phase"] == "standby"
        assert report["metrics"]["agent_persistence"] == {
            "present_tables": 6,
            "required_tables": 6,
            "checkpoint_readable": True,
            "store_readable": True,
        }
        async with db.sessions() as session:
            events = (
                await session.scalars(
                    select(AuditRecord.action)
                    .where(
                        AuditRecord.actor_id == current.internal_id,
                        AuditRecord.resource_id == ComponentKey.AGENT_PERSISTENCE,
                    )
                    .order_by(AuditRecord.id)
                )
            ).all()
        assert (
            events
            == [
                "security.agent_persistence.initialization_requested",
                "security.agent_persistence.initialization_completed",
            ]
            * 2
        )
