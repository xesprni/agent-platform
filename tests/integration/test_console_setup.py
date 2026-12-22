"""首次设置通过真实 MySQL 和 HTTP 入口验证；只使用显式提供的隔离测试库。"""

import asyncio
import os
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import inspect, select

from agent_platform.api.app import create_app
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.console_setup import (
    ConfigureAdministrator,
    ConsoleSetup,
)
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.initialize import initialize
from agent_platform.bootstrap.schema import SchemaDefaults
from agent_platform.entrypoints.signing_key_init import initialize_key
from agent_platform.modules.agents.builtin_skills import BuiltinSkillInstaller, ZenJdmSkillTemplate
from agent_platform.modules.agents.models import AgentAsset
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.constants import AccountAuditAction
from agent_platform.modules.identity.models import Identity
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration
PASSWORD = "synthetic-first-admin-password"
ORIGIN = "https://console.test"


@pytest.fixture
async def installation(tmp_path):
    target = os.environ.get("AGENT_PLATFORM_SETUP_QA_DATABASE_URL")
    if not target:
        pytest.skip("需要显式 AGENT_PLATFORM_SETUP_QA_DATABASE_URL 隔离 MySQL 库和已创建的项目表")
    private = tmp_path / "private.pem"
    initialize_key(private, tmp_path / "public.pem")
    settings = Settings(
        _env_file=None,
        database_url=target,
        bootstrap_tenant_id=new_id(),
        bootstrap_password=None,
        web_setup_enabled=True,
        secret_key=SecretStr("synthetic-console-setup-test-signing-key"),
        credential_key=SecretStr(Fernet.generate_key().decode()),
        jwt_private_key_file=str(private),
        jwt_public_key_file=str(tmp_path / "public.pem"),
        auth_trusted_origins=[ORIGIN],
    )
    database = Database(settings)
    try:
        yield database, settings
    finally:
        await database.close()


async def test_concurrent_first_visit_and_login(installation):
    database, settings = installation
    app = create_app(settings)
    app.state.database = database
    url = "/admin/riskcenter/auth/setup"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        status = await client.get(url)
        assert status.json() == {
            "state": "required",
            "password_min_length": settings.password_min_length,
        }
        assert status.headers["cache-control"] == "no-store"
        body = {"username": "operator", "password": PASSWORD}
        assert (await client.post(url, json=body)).status_code == 403
        csrf = (await client.get("/admin/riskcenter/auth/csrf")).json()["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        for invalid, expected in [
            ({"password": "short"}, 422),
            ({"username": "has space"}, 422),
            ({"tenant_id": "other"}, 422),
        ]:
            response = await client.post(url, json=body | invalid, headers=headers)
            assert response.status_code == expected
            assert PASSWORD not in response.text
        names = ["first", "second"]
        results = await asyncio.gather(
            *[client.post(url, json=body | {"username": name}, headers=headers) for name in names]
        )
        assert sorted(result.status_code for result in results) == [201, 409]
        winner = names[next(i for i, result in enumerate(results) if result.status_code == 201)]
        assert (
            next(r for r in results if r.status_code == 409).json()["error"]["code"]
            == "SETUP_COMPLETE"
        )
        assert (await client.get(url)).json()["state"] == "complete"
        login = await client.post(
            "/admin/riskcenter/auth/login", json={"username": winner, "password": PASSWORD}, headers=headers
        )
        assert login.status_code == 200
        grant = login.json()
        assert not grant["user"]["is_admin"] and not grant["user"]["permissions"]
        assert not grant["user"]["mfa_enabled"] and grant["user"]["mfa_required"]
        protected = await client.get(
            "/admin/riskcenter/accounts",
            headers={"Authorization": f"Bearer {grant['access_token']}"},
        )
        assert protected.status_code == 403 and protected.json()["error"]["code"] == "MFA_REQUIRED"
    async with database.engine.connect() as connection:
        tables = await connection.run_sync(lambda sync: set(inspect(sync).get_table_names()))
        assert SchemaDefaults.SDK_TABLES <= tables
    async with database.sessions() as session:
        identities = (
            await session.scalars(
                select(Identity).where(Identity.tenant_id == settings.bootstrap_tenant_id)
            )
        ).all()
        assert len(identities) == 1 and identities[0].username == winner and identities[0].is_admin
        assert identities[0].password_hash.startswith("$argon2")
        assert await session.scalar(
            select(AgentAsset.id).where(
                AgentAsset.uid == ZenJdmSkillTemplate.asset_uid(settings.bootstrap_tenant_id)
            )
        )
        assert await session.scalar(
            select(AuditRecord.id).where(
                AuditRecord.tenant_id == settings.bootstrap_tenant_id,
                AuditRecord.action == AccountAuditAction.CREATED,
            )
        )


async def test_failed_install_rolls_back_and_legacy_human_closes_setup(installation, monkeypatch):
    database, settings = installation
    setup = ConsoleSetup(database, settings)
    command = ConfigureAdministrator(username="operator", password=SecretStr(PASSWORD))
    with monkeypatch.context() as patch:
        patch.setattr(
            BuiltinSkillInstaller,
            "install_for_actor",
            AsyncMock(side_effect=RuntimeError("模拟中断")),
        )
        with pytest.raises(RuntimeError, match="模拟中断"):
            await setup.configure(command)
    assert (await setup.status()).state == "required"
    await setup.configure(command)
    assert (await setup.status()).state == "complete"
    legacy = settings.model_copy(update={"bootstrap_tenant_id": new_id()})
    async with database.sessions.begin() as session:
        session.add(
            Identity(
                tenant_id=legacy.bootstrap_tenant_id,
                username="old",
                kind="human",
                enabled=False,
                permissions=[],
            )
        )
    assert (await ConsoleSetup(database, legacy).status()).state == "complete"
    with pytest.raises(DomainError, match="系统已初始化"):
        await ConsoleSetup(database, legacy).configure(command)


async def test_sdk_failure_keeps_first_setup_open_and_installed_setup_skips_ddl(
    installation, monkeypatch
):
    database, settings = installation
    setup = ConsoleSetup(database, settings)
    command = ConfigureAdministrator(username="operator", password=SecretStr(PASSWORD))
    with monkeypatch.context() as patch:
        unavailable = AsyncMock(side_effect=DomainError("SDK_INITIALIZATION_BUSY", "初始化繁忙", 409))
        patch.setattr(setup.sdk_schema, "initialize", unavailable)
        assert (await setup.status()).state == "required"
        with pytest.raises(DomainError) as rejected:
            await setup.configure(command)
        assert rejected.value.code == "SDK_INITIALIZATION_BUSY"
        unavailable.assert_awaited_once()
        assert (await setup.status()).state == "required"

    await setup.configure(command)
    repeated = AsyncMock()
    monkeypatch.setattr(setup.sdk_schema, "initialize", repeated)
    assert (await setup.status()).state == "complete"
    with pytest.raises(DomainError) as complete:
        await setup.configure(command)
    assert complete.value.code == "SETUP_COMPLETE"
    repeated.assert_not_awaited()


async def test_headless_bootstrap(installation, monkeypatch):
    database, settings = installation
    headless = settings.model_copy(update={"bootstrap_password": SecretStr(PASSWORD)})
    assert (await ConsoleSetup(database, headless).status()).state == "pending"
    monkeypatch.setattr("agent_platform.bootstrap.initialize.Settings", lambda: headless)
    await initialize()
    await initialize()
    assert (await ConsoleSetup(database, settings).status()).state == "complete"


async def test_web_setup_switch_controls_first_creation_only(installation):
    database, settings = installation
    disabled = ConsoleSetup(database, settings.model_copy(update={"web_setup_enabled": False}))
    command = ConfigureAdministrator(username="owner", password=SecretStr(PASSWORD))
    assert (await disabled.status()).state == "pending"
    with pytest.raises(DomainError) as closed:
        await disabled.configure(command)
    assert closed.value.code == "SETUP_UNAVAILABLE"
    enabled = ConsoleSetup(database, settings)
    await enabled.configure(command)
    for setup in (disabled, enabled):
        assert (await setup.status()).state == "complete"
        with pytest.raises(DomainError) as completed:
            await setup.configure(command)
        assert completed.value.code == "SETUP_COMPLETE"
