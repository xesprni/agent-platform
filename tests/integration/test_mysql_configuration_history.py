"""无Git命令时，真实MySQL仍完整保存规则、Skill和Agent历史及原子发布事实。"""

import os
import shutil
from collections.abc import AsyncIterator
from copy import deepcopy

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url
from test_core import candidate, published

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.config_diff import AgentConfigDiff, AgentDiffService
from agent_platform.modules.agents.management_schemas import AgentDiffQuery
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateAgentCommand,
    CreateSkillCommand,
    ModelConnectionCommand,
    ModelCredential,
    SkillBinding,
    UpdateAgentCommand,
    UpdateModelConnectionCommand,
    UpdateSkillCommand,
)
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.models import Change, Publication
from agent_platform.modules.changes.schemas import PublishCommand, RollbackCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


@pytest.fixture
async def history_environment(
    tmp_path, monkeypatch
) -> AsyncIterator[tuple[Database, Settings, Actor]]:
    """连接前验证显式隔离端点；空PATH保证无Git依赖，只创建随机租户身份。"""
    settings = Settings()
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host == "127.0.0.1"
    assert url.port == make_url(os.environ["AGENT_PLATFORM_TEST_DATABASE_URL"]).port and not url.query
    monkeypatch.setenv("PATH", str(tmp_path / "without-executables"))
    assert shutil.which("git") is None
    assert "git_mirror_path" not in Settings.model_fields
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id="mysql-history-" + new_id())
    )
    try:
        yield database, settings, actor
    finally:
        await database.close()


async def test_policy_history_reload_diff_rollback_and_idempotency(history_environment):
    """发布与回退只依赖MySQL；新响应明确存储，既有Git列保留但不公开。"""
    database, settings, actor = history_environment
    policy, first = await published(history_environment)
    assert first.mirror_status == "NOT_REQUIRED" and first.commit_sha is None
    async with database.sessions() as session:
        original = await session.scalar(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == policy.id, PolicyVersion.version == 1
            )
        )
        original_bundle, original_digest = deepcopy(original.bundle), original.content_digest
    _, second_change_id = await candidate(
        database, settings, actor, policy_id=policy.uid, base_version=1, value=2
    )
    publish_command = PublishCommand(idempotency_key=new_id())
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        difference = await rules.diff(second_change_id, actor)
        lines = str(difference["diff"]).splitlines()
        assert any(line.startswith("-") and '"score": "1"' in line for line in lines)
        assert any(line.startswith("+") and '"score": "2"' in line for line in lines)
        second = await rules.publish(second_change_id, publish_command, actor)
        assert second.version == 2 and second.mirror_status == "NOT_REQUIRED"
        assert (await rules.publish(second_change_id, publish_command, actor)).id == second.id
        response = (await rules.project_publication(second)).model_dump(mode="json")
        assert response["storage"] == "mysql"
        assert not {"mirror_status", "commit_sha", "mirror_attempted_at"} & response.keys()
        tool_response = await RuleToolGateway._publication(session, second)
        assert tool_response["storage"] == "mysql" and "mirror_status" not in tool_response
    # 仅本测试租户模拟升级前历史列，证明退役不会重写既有证据或重新要求Git。
    async with database.sessions.begin() as session:
        await session.execute(
            update(Publication)
            .where(Publication.id == first.id)
            .values(mirror_status="SYNCED", commit_sha="a" * 40)
        )
    await database.close()
    restarted = Database(settings)
    try:
        async with restarted.sessions() as session:
            rules = RuleService(session, settings)
            loaded_policy = await rules.get_policy(policy.uid, actor)
            assert loaded_policy.active_version == 2
            versions = (
                await session.scalars(
                    select(PolicyVersion)
                    .where(
                        PolicyVersion.policy_id == policy.id,
                        PolicyVersion.tenant_id == actor.tenant_id,
                    )
                    .order_by(PolicyVersion.version)
                )
            ).all()
            assert [row.version for row in versions] == [1, 2]
            assert (
                versions[0].bundle == original_bundle
                and versions[0].content_digest == original_digest
            )
            assert all(row.content_digest == digest(row.bundle) for row in versions)
            legacy = await session.get(Publication, first.id)
            assert legacy.mirror_status == "SYNCED" and legacy.commit_sha == "a" * 40
            assert (await rules.project_publication(legacy)).model_dump(mode="json")[
                "storage"
            ] == "mysql"
            rollback_command = RollbackCommand(
                idempotency_key=new_id(),
                target_version=1,
                expected_version=2,
                reason="合成测试恢复已审核版本并保留历史",
            )
            rollback = await rules.rollback(policy.uid, rollback_command, actor)
            assert rollback.version == 1 and rollback.mirror_status == "NOT_REQUIRED"
            assert (await rules.rollback(policy.uid, rollback_command, actor)).id == rollback.id
            assert (await rules.get_policy(policy.uid, actor)).active_version == 1
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(Publication)
                    .where(Publication.policy_id == policy.id)
                )
                == 3
            )
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(PolicyVersion)
                    .where(PolicyVersion.policy_id == policy.id)
                )
                == 2
            )
            actions = (
                await session.scalars(
                    select(AuditRecord.action).where(
                        AuditRecord.tenant_id == actor.tenant_id,
                        AuditRecord.resource_id == policy.uid,
                    )
                )
            ).all()
            assert actions.count("policy.publish") == 2 and actions.count("policy.rollback") == 1
            foreign = actor.model_copy(update={"tenant_id": f"other-{new_id()}"})
            with pytest.raises(DomainError):
                await rules.get_policy(policy.uid, foreign)
    finally:
        await restarted.close()


async def test_skill_and_agent_history_reload_pin_dependencies_diff_and_rollback(
    history_environment,
):
    """原Skill正文、发布后的最终依赖摘要及回退跨新连接池保持精确，不调用模型。"""
    database, settings, actor = history_environment
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        skill = await assets.create_skill(
            CreateSkillCommand(name="历史分析方法", content="# 第一版方法\n核对固定版本。"), actor
        )
        model = await assets.create_model(
            ModelConnectionCommand(
                name="仅保存配置不请求",
                base_url="http://127.0.0.1:9/v1",
                model_ids=["synthetic"],
                credential=ModelCredential(api_key="synthetic-not-a-live-secret"),
            ),
            actor,
        )
        config = CreateAgentCommand(name="MySQL历史助手").config
        config.model.connection_id, config.model.model_id = str(model["id"]), "synthetic"
        config.model.streaming = False
        config.skills = [SkillBinding(skill_id=str(skill["id"]), revision=1)]
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(
            CreateAgentCommand(name="MySQL历史助手", config=config), actor
        )
        profile_id, skill_id = str(profile["id"]), str(skill["id"])
        await profiles.publish(profile_id, 1, actor)
        first = deepcopy(await profiles.version(profile_id, 1, actor))
        old_snapshot = deepcopy(
            await profiles.snapshot(await profiles.get(profile_id, actor), 1, actor)
        )
        await assets.update_skill(
            skill_id,
            UpdateSkillCommand(
                expected_revision=1, content="# 第二版方法\n比较固定样本与版本差异。"
            ),
            actor,
        )
        await assets.update_model(
            str(model["id"]),
            UpdateModelConnectionCommand(expected_revision=1, name="模型第二个配置修订"),
            actor,
        )
        config.skills = [SkillBinding(skill_id=skill_id, revision=2)]
        await profiles.update(
            profile_id, UpdateAgentCommand(expected_revision=1, config=config), actor
        )
        await profiles.publish(profile_id, 2, actor)
        second = deepcopy(await profiles.version(profile_id, 2, actor))
    await database.close()
    restarted = Database(settings)
    try:
        async with restarted.sessions() as session:
            assets = AgentAssetService(session, settings)
            before = await assets.version_detail(skill_id, AssetKinds.SKILL, 1, actor)
            after = await assets.version_detail(skill_id, AssetKinds.SKILL, 2, actor)
            assert before["config"] == {"content": "# 第一版方法\n核对固定版本。", "files": []}
            assert after["config"] == {
                "content": "# 第二版方法\n比较固定样本与版本差异。",
                "files": [],
            }
            assert before["digest"] == digest(before["config"]) and after["digest"] == digest(
                after["config"]
            )
            assert AgentConfigDiff.compare(before["config"], after["config"])["changes"]
            profiles = AgentProfileService(session, settings)
            assert await profiles.version(profile_id, 1, actor) == first
            assert await profiles.version(profile_id, 2, actor) == second
            assert first["dependency_bindings"] == {"model_revision": 1, "mcp_revisions": {}}
            assert second["dependency_bindings"] == {"model_revision": 2, "mcp_revisions": {}}
            for saved in (first, second):
                assert saved["digest"] == digest(
                    {"config": saved["config"], "dependency_bindings": saved["dependency_bindings"]}
                )
            difference = await AgentDiffService(session, settings).diff(
                profile_id, AgentDiffQuery(from_revision=1, to_revision=2), actor
            )
            assert (
                difference["from_digest"] == first["digest"]
                and difference["to_digest"] == second["digest"]
            )
            assert {change["path"] for change in difference["changes"]} >= {
                "/config/skills/0/revision",
                "/dependency_bindings/model_revision",
            }
            fixed = await profiles.snapshot(await profiles.get(profile_id, actor), 1, actor)
            assert fixed == old_snapshot
            assert fixed["skills"][0]["revision"] == 1 and fixed["model"]["revision"] == 1
            assert "synthetic-not-a-live-secret" not in str(fixed)
            reverted = await profiles.rollback(profile_id, 1, actor)
            assert reverted["active_revision"] == 1 and reverted["revision"] == 2
            assert await profiles.version(profile_id, 2, actor) == second
            foreign = actor.model_copy(update={"tenant_id": f"other-{new_id()}"})
            with pytest.raises(DomainError):
                await assets.version_detail(skill_id, AssetKinds.SKILL, 1, foreign)
            with pytest.raises(DomainError):
                await profiles.version(profile_id, 1, foreign)
    finally:
        await restarted.close()


async def test_mysql_publication_history_rolls_back_as_one_transaction(history_environment):
    """版本、Publication、指针与发布审计同事务失败时全部撤销，无额外历史副本。"""
    database, settings, actor = history_environment
    policy_id, change_id = await candidate(database, settings, actor)
    publication_id = None
    with pytest.raises(RuntimeError, match="合成提交失败"):
        async with database.sessions.begin() as session:
            publication = await RuleService(session, settings, autocommit=False).publish(
                change_id, PublishCommand(idempotency_key=new_id()), actor
            )
            publication_id = publication.id
            assert publication.mirror_status == "NOT_REQUIRED"
            raise RuntimeError("合成提交失败")
    async with database.sessions() as session:
        assert await session.get(Publication, publication_id) is None
        assert (
            await session.scalar(select(Policy).where(Policy.uid == policy_id))
        ).active_version is None
        assert (
            await session.scalar(select(Change).where(Change.uid == change_id))
        ).status == "APPROVED"
        assert (
            await session.scalar(
                select(func.count())
                .select_from(PolicyVersion)
                .where(
                    PolicyVersion.policy_id.in_(select(Policy.id).where(Policy.uid == policy_id))
                )
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(
                    AuditRecord.tenant_id == actor.tenant_id,
                    AuditRecord.resource_id == policy_id,
                    AuditRecord.action == "policy.publish",
                )
            )
            == 0
        )
