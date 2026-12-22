"""Profile 发布/回退跨全新业务池及独立 Python 进程加载。"""
import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Final

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from pydantic import TypeAdapter
from sqlalchemy import select, update
from sqlalchemy.engine import make_url
from test_agent_configuration import configured

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateThreadCommand,
    UpdateAgentCommand,
    UpdateModelConnectionCommand,
)
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor, Permission
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


class ProfileProbePaths:
    """子进程仅可执行仓库内固定只读探针。"""

    SCRIPT: Final = Path(__file__).resolve().parents[1] / "support" / "profile_restart_probe.py"


async def probe_process(profile_id: str, actor: Actor) -> JsonObject:
    """独立解释器无父进程服务/ORM缓存；超时或取消时终止并等待自己的子进程。"""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(ProfileProbePaths.SCRIPT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        payload = json.dumps({"profile_id": profile_id, "actor": actor.model_dump(mode="json")})
        stdout, stderr = await asyncio.wait_for(process.communicate(payload.encode()), timeout=20)
        assert process.returncode == 0, stderr.decode()
        value = TypeAdapter(JsonObject).validate_json(stdout)
        assert value["pid"] != os.getpid()
        return value
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


@pytest.fixture
async def environment() -> AsyncIterator[tuple[Database, Settings, Actor]]:
    """连接前确认隔离地址；结束停用精确合成身份，保留修订与审计证据。"""
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy"
    assert url.host in {"127.0.0.1", "::1"} and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306")) and not url.query
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=f"agent-reload-{new_id()}", username="profile-reload-test", permissions=frozenset(item.value for item in Permission)))
    try:
        yield database, settings, actor
    finally:
        try:
            async with database.sessions.begin() as session:
                await session.execute(
                    update(Identity)
                    .where(
                        Identity.id == actor.internal_id,
                        Identity.tenant_id == actor.tenant_id,
                    )
                    .values(enabled=False)
                )
        finally:
            await database.close()


async def test_published_profile_reload_and_rollback_preserve_pinned_facts(environment) -> None:
    """真实 MySQL 重建 pool/session 后只移动生效指针，不重写历史和已绑定会话。"""
    database, settings, actor = environment
    profile, model, _ = await configured(environment)
    profile_id = str(profile["id"])
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        row = await profiles.get(profile_id, actor)
        original_snapshot = await profiles.snapshot(row, 1, actor)
        original_revision = await profiles.revision(row, 1)
        original_digest, original_config = original_revision.digest, original_revision.config
        config = AgentConfigLoader.load(original_config).config
        await AgentAssetService(session, settings).update_model(
            str(model["id"]),
            UpdateModelConnectionCommand(expected_revision=1, name="模型资产第二修订"),
            actor,
        )
        await profiles.update(
            profile_id, UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        await profiles.publish(profile_id, 2, actor)
        await profiles.update(
            profile_id, UpdateAgentCommand(expected_revision=2, config=config), actor
        )
    thread = await ConversationService(database, settings).create(
        CreateThreadCommand(profile_id=profile_id), actor
    )
    assert thread["profile_revision"] == 2
    # 彻底释放首个池，后续服务没有旧 Session/ORM 实例或进程内配置缓存可用。
    await database.close()
    published_probe = await probe_process(profile_id, actor)
    assert published_probe["active_revision"] == 2 and published_probe["revision"] == 3
    restarted = Database(settings)
    try:
        async with restarted.sessions() as session:
            profiles = AgentProfileService(session, settings)
            row = await profiles.get(profile_id, actor)
            assert row.active_revision == 2 and row.revision == 3
            active = await profiles.snapshot(row, 2, actor)
            assert active["model"]["revision"] == 2
            assert published_probe["snapshot"] == active
            with pytest.raises(DomainError) as unpublished:
                await profiles.rollback(profile_id, 3, actor)
            assert unpublished.value.code == "AGENT_NOT_PUBLISHED"
        async with restarted.sessions() as session:
            profiles = AgentProfileService(session, settings)
            reverted = await profiles.rollback(profile_id, 1, actor)
            assert reverted["active_revision"] == 1 and reverted["revision"] == 3
            row = await profiles.get(profile_id, actor)
            assert await profiles.snapshot(row, 1, actor) == original_snapshot
            revision = await profiles.revision(row, 1)
            assert revision.digest == original_digest and revision.config == original_config
            assert (await profiles.revision(row, 2)).published
            audit = await session.scalar(
                select(AuditRecord).where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.resource_id == profile_id,
                    AuditRecord.action == "agent.rollback",
                )
            )
            assert audit is not None and audit.payload == {"revision": 1}
        conversations = ConversationService(restarted, settings)
        async with restarted.sessions() as session:
            existing = await conversations.thread(session, str(thread["id"]), actor)
            assert existing.profile_revision == 2
        new_thread = await conversations.create(CreateThreadCommand(profile_id=profile_id), actor)
        assert new_thread["profile_revision"] == 1
    finally:
        await restarted.close()
    # 再次新建池确认回退也是持久事实，而非刚才 Session 的内存状态。
    final_database = Database(settings)
    try:
        async with final_database.sessions() as session:
            profiles = AgentProfileService(session, settings)
            row = await profiles.get(profile_id, actor)
            assert row.active_revision == 1 and row.revision == 3
            rows = (
                await session.scalars(
                    select(AgentProfileRevision)
                    .where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == profile_id).scalar_subquery())
                    .order_by(AgentProfileRevision.revision)
                )
            ).all()
            assert [item.published for item in rows] == [True, True, False]
            assert rows[0].digest == original_digest
    finally:
        await final_database.close()
    rollback_probe = await probe_process(profile_id, actor)
    assert rollback_probe["active_revision"] == 1 and rollback_probe["revision"] == 3
    assert rollback_probe["snapshot"] == original_snapshot
    assert rollback_probe["pid"] != published_probe["pid"]
