"""真实隔离 MySQL 验证内置指南的幂等安装、身份、软删保留和原子回滚。"""

import asyncio
import os

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.builtin_skills import BuiltinSkillInstaller, ZenJdmSkillTemplate
from agent_platform.modules.agents.management_schemas import DeleteAssetCommand
from agent_platform.modules.agents.models import AgentAsset, AgentAssetRevision
from agent_platform.modules.agents.schemas import CreateSkillCommand, UpdateSkillAssetCommand
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.constants import CredentialState
from agent_platform.modules.identity.models import Identity
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def installation_environment():
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if not env_file or not expected_port:
        pytest.skip("需要显式隔离 QA 配置和 MySQL 端口")
    settings = Settings(_env_file=env_file)
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host in {"127.0.0.1", "::1"}
    assert url.port == int(expected_port) and not url.query
    database = Database(settings)
    tenant_id = f"builtin-skill-{new_id()}"
    actor = await persisted_actor(database, ActorFixtureOptions(
        tenant_id=tenant_id, username="builtin-installer", is_admin=True,
        password_hash="synthetic-password-hash-not-used-for-login",
    ))
    scoped = settings.model_copy(update={"bootstrap_tenant_id": tenant_id, "bootstrap_username": actor.username})
    try:
        yield database, scoped, actor
    finally:
        await database.close()


async def test_install_reinstall_preserves_customization_disabled_and_deleted(installation_environment):
    database, settings, actor = installation_environment
    installer = BuiltinSkillInstaller(database, settings)
    first = await installer.install()
    assert first.created and first.revision == 1 and first.enabled
    repeated = await installer.install()
    assert repeated.asset_id == first.asset_id and not repeated.created
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        exact = await assets.version_detail(first.asset_id, AssetKinds.SKILL, 1, actor)
        await assets.update_skill_asset(first.asset_id, UpdateSkillAssetCommand(
            expected_revision=1, name="我自己的指南", content="# 已定制正文", enabled=False,
        ), actor)
    disabled = await installer.install()
    assert not disabled.created and not disabled.enabled and disabled.revision == 2
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        current = await assets.describe(await assets.get(first.asset_id, AssetKinds.SKILL, actor))
        assert current["name"] == "我自己的指南" and current["content"] == "# 已定制正文"
        assert (await assets.version_detail(first.asset_id, AssetKinds.SKILL, 1, actor)) == exact
        await assets.delete(first.asset_id, AssetKinds.SKILL, DeleteAssetCommand(
            expected_revision=2, reason="验证删除后部署不复活",
        ), actor)
    deleted = await installer.install()
    assert not deleted.created and deleted.deleted_at is not None and not deleted.enabled
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == actor.tenant_id,
            AuditRecord.resource_id == first.asset_id,
            AuditRecord.action == "agent_asset.skill.create",
        )) == 1
        assert await session.scalar(select(func.count()).select_from(AgentAssetRevision).where(
            AgentAssetRevision.asset_id == select(AgentAsset.id).where(AgentAsset.uid == first.asset_id).scalar_subquery(),
        )) == 2


async def test_same_display_name_is_not_an_installation_identity(installation_environment):
    database, settings, actor = installation_environment
    async with database.sessions() as session:
        ordinary = await AgentAssetService(session, settings).create_skill(
            CreateSkillCommand(name=ZenJdmSkillTemplate.NAME, content="# 用户内容"), actor,
        )
    result = await BuiltinSkillInstaller(database, settings).install()
    assert result.created and result.asset_id != ordinary["id"]
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        assert (await assets.describe(await assets.get(ordinary["id"], AssetKinds.SKILL, actor)))["content"] == "# 用户内容"


@pytest.mark.parametrize("changes", [
    {"is_admin": False}, {"enabled": False}, {"password_hash": None},
    {"credential_state": CredentialState.RESET_REQUIRED}, {"kind": "service"},
    {"authz_mode": "legacy"},
])
async def test_ineligible_deployment_identity_never_installs(installation_environment, changes):
    database, settings, actor = installation_environment
    async with database.sessions.begin() as session:
        await session.execute(update(Identity).where(Identity.id == actor.internal_id).values(**changes))
    with pytest.raises(DomainError, match="有效人工管理员") as denied:
        await BuiltinSkillInstaller(database, settings).install()
    assert denied.value.code == "BUILTIN_SKILL_ADMIN_REQUIRED"
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentAsset).where(AgentAsset.tenant_id == actor.tenant_id)) == 0


async def test_missing_deployment_identity_does_not_bootstrap_an_account(installation_environment):
    database, settings, actor = installation_environment
    wrong = settings.model_copy(update={"bootstrap_username": "not-present"})
    with pytest.raises(DomainError) as denied:
        await BuiltinSkillInstaller(database, wrong).install()
    assert denied.value.code == "BUILTIN_SKILL_ADMIN_REQUIRED"
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(Identity).where(Identity.tenant_id == actor.tenant_id)) == 1


async def test_atomic_failure_rolls_back_asset_revision_and_audit(installation_environment, monkeypatch):
    database, settings, actor = installation_environment
    original = AgentAssetService.create_builtin_skill

    async def fail_after_flush(service, command, principal, *, asset_uid):
        await original(service, command, principal, asset_uid=asset_uid)
        raise RuntimeError("合成提交前故障")

    monkeypatch.setattr(AgentAssetService, "create_builtin_skill", fail_after_flush)
    with pytest.raises(RuntimeError, match="合成提交前故障"):
        await BuiltinSkillInstaller(database, settings).install()
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentAsset).where(AgentAsset.tenant_id == actor.tenant_id)) == 0
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(AuditRecord.tenant_id == actor.tenant_id)) == 0


async def test_concurrent_installers_use_one_asset_and_one_audit(installation_environment, monkeypatch):
    database, settings, actor = installation_environment
    other = await persisted_actor(database, ActorFixtureOptions(
        tenant_id=actor.tenant_id, username="another-admin", is_admin=True, password_hash="synthetic-hash",
    ))
    second_settings = settings.model_copy(update={"bootstrap_username": other.username})
    original = BuiltinSkillInstaller._existing
    ready = asyncio.Event()
    arrived = 0

    async def synchronize_missing(assets, principal, uid):
        nonlocal arrived
        result = await original(assets, principal, uid)
        if result is None:
            arrived += 1
            if arrived == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=10)
        return result

    monkeypatch.setattr(BuiltinSkillInstaller, "_existing", staticmethod(synchronize_missing))
    results = await asyncio.gather(
        BuiltinSkillInstaller(database, settings).install(),
        BuiltinSkillInstaller(database, second_settings).install(),
    )
    assert results[0].asset_id == results[1].asset_id
    assert sum(result.created for result in results) == 1
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentAsset).where(AgentAsset.tenant_id == actor.tenant_id)) == 1
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(AuditRecord.tenant_id == actor.tenant_id)) == 1


async def test_tenant_installations_are_separate_and_existing_receipt_revalidates_admin(installation_environment):
    database, settings, actor = installation_environment
    other = await persisted_actor(database, ActorFixtureOptions(
        tenant_id=f"builtin-other-{new_id()}", username=actor.username, is_admin=True, password_hash="synthetic-hash",
    ))
    first = await BuiltinSkillInstaller(database, settings).install()
    other_settings = settings.model_copy(update={"bootstrap_tenant_id": other.tenant_id})
    second = await BuiltinSkillInstaller(database, other_settings).install()
    assert first.asset_id != second.asset_id
    async with database.sessions.begin() as session:
        await session.execute(update(Identity).where(Identity.id == actor.internal_id).values(enabled=False))
    with pytest.raises(DomainError) as denied:
        await BuiltinSkillInstaller(database, settings).install()
    assert denied.value.code == "BUILTIN_SKILL_ADMIN_REQUIRED"


async def test_reserved_identity_collision_never_overwrites_another_asset_kind(installation_environment):
    database, settings, actor = installation_environment
    uid = ZenJdmSkillTemplate.asset_uid(actor.tenant_id)
    async with database.sessions.begin() as session:
        session.add(AgentAsset(
            uid=uid, tenant_id=actor.tenant_id, kind=AssetKinds.MODEL,
            name="合成标识冲突资产", description="保留原事实", revision=1, enabled=False,
        ))
    with pytest.raises(DomainError) as conflict:
        await BuiltinSkillInstaller(database, settings).install()
    assert conflict.value.code == "BUILTIN_SKILL_CONFLICT"
    async with database.sessions() as session:
        row = await session.scalar(select(AgentAsset).where(
            AgentAsset.uid == uid, AgentAsset.tenant_id == actor.tenant_id,
        ))
        assert row.kind == AssetKinds.MODEL and row.name == "合成标识冲突资产" and not row.enabled
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == actor.tenant_id,
        )) == 0
