"""真实隔离 MySQL：Skill 管理的权限、并发幂等、CAS、审计与回执原子性。"""

import asyncio
import json
import os
from dataclasses import dataclass, replace

import pytest
from agent_run_fixtures import accepted_agent_run
from identity_fixtures import ActorFixtureOptions, persisted_actor
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.models import (
    AgentAsset,
    AgentAssetRevision,
    AgentProfile,
    AgentToolReceipt,
)
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateSkillCommand,
    ResourcePermissions,
    ScopedToolOptions,
    SkillResourceScope,
)
from agent_platform.modules.agents.tools.skills import SKILL_TOOL_SCHEMAS, AgentSkillGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.schemas import RunClaim
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@dataclass(frozen=True, kw_only=True)
class SkillGatewayCase:
    """每例使用随机租户，只操作真实服务接受的 Profile/线程/父运行。"""

    database: Database
    settings: Settings
    actor: Actor
    config: AgentConfig
    claim: RunClaim

    async def call(self, name: str, arguments: JsonObject, call_id: str) -> JsonObject:
        return await AgentSkillGateway(self.database, self.settings).run(
            name, arguments, call_id, self.claim, self.config)

    async def scoped(self, scope: SkillResourceScope) -> "SkillGatewayCase":
        config = self.config.model_copy(deep=True)
        config.permissions.skill_scope = scope
        if scope.mode != "tenant":
            config.tools.builtin.remove("skills.create")
        parent = await accepted_agent_run((self.database, self.settings, self.actor), config, scenario="skill-scope")
        claim = await RunService(self.database, self.settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        return replace(self, config=config, claim=claim)


@pytest.fixture
async def skill_gateway_case():
    env_file = os.environ.get("AGENT_PLATFORM_ACCOUNT_QA_ENV_FILE")
    expected_port = os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT")
    if not env_file or not expected_port:
        pytest.skip("需要显式隔离 QA 配置和 MySQL 端口")
    settings = Settings(_env_file=env_file)
    url = make_url(settings.database_url)
    assert url.drivername == "mysql+asyncmy" and url.host in {"127.0.0.1", "::1"}
    assert url.port == int(expected_port) and not url.query
    database = Database(settings)
    actor = await persisted_actor(database, ActorFixtureOptions(tenant_id=f"skill-tool-{new_id()}", username="skill-tool"))
    config = AgentConfig(tools=ScopedToolOptions(builtin=list(SKILL_TOOL_SCHEMAS)),
                         permissions=ResourcePermissions(skill_scope=SkillResourceScope(mode="tenant")))
    config.memory.context_token_budget = 128000
    config.execution.max_tokens = 200000
    try:
        parent = await accepted_agent_run((database, settings, actor), config, scenario="skill-tools")
        claim = await RunService(database, settings).claim(parent.uid, kind="AGENT")
        assert claim is not None
        yield SkillGatewayCase(database=database, settings=settings, actor=actor, config=config, claim=claim)
    finally:
        async with database.sessions.begin() as session:
            await session.execute(update(Identity).where(Identity.tenant_id == actor.tenant_id).values(enabled=False))
        await database.close()


async def test_concurrent_create_and_full_revision_lifecycle(skill_gateway_case):
    case = skill_gateway_case
    command: JsonObject = {"name": "分析步骤", "content": "首版", "files": [{"path": "refs/example.md", "content": "参考"}]}
    first, repeated = await asyncio.gather(case.call("skills.create", command, "create"), case.call("skills.create", command, "create"))
    assert first == repeated
    identifier = str(first["id"])
    async with case.database.sessions() as session:
        assert (await AgentAssetService(session, case.settings).list(AssetKinds.SKILL, case.actor, 0, 25))["total"] == 1
    with pytest.raises(DomainError, match="同一工具调用"):
        await case.call("skills.create", {"name": "另一个", "content": "正文"}, "create")
    updated = await case.call("skills.update", {"skill_id": identifier, "expected_revision": 1, "name": "新名称", "content": "二版", "enabled": False}, "update")
    assert updated["revision"] == 2 and updated["enabled"] is False and updated["files"] == first["files"]
    historical = await case.call("skills.get", {"skill_id": identifier, "revision": 1}, "history")
    assert historical["config"]["content"] == "首版"
    versions = await case.call("skills.list_versions", {"skill_id": identifier, "limit": 1}, "versions")
    assert versions["total"] == 2 and len(versions["items"]) == 1
    assert "config" not in versions["items"][0]
    with pytest.raises(DomainError) as conflict:
        await case.call("skills.update", {"skill_id": identifier, "expected_revision": 1, "content": "覆盖"}, "stale")
    assert conflict.value.code == "REVISION_CONFLICT"
    reenabled = await case.call("skills.update", {"skill_id": identifier, "expected_revision": 2, "enabled": True}, "enable")
    assert reenabled["revision"] == 3
    deleted = await case.call("skills.delete", {"skill_id": identifier, "expected_revision": 3, "reason": "合成测试删除技能"}, "delete")
    assert deleted["deleted_at"] and not deleted["enabled"]
    assert (await case.call("skills.list", {}, "list"))["total"] == 0
    assert (await case.call("skills.list", {"include_deleted": True}, "deleted-list"))["total"] == 1
    assert (await case.call("skills.get", {"skill_id": identifier, "revision": 1}, "after-delete"))["config"] == historical["config"]
    assert await case.call("skills.create", command, "create") == first
    with pytest.raises(DomainError) as missing:
        await case.call("skills.get", {"skill_id": identifier, "revision": 99}, "missing")
    assert missing.value.code == "ASSET_REVISION_NOT_FOUND"


async def test_scope_filters_before_count_page_and_rejects_broadening(skill_gateway_case):
    case = skill_gateway_case
    a = await case.call("skills.create", {"name": "允许", "content": "a"}, "a")
    b = await case.call("skills.create", {"name": "其他", "content": "b"}, "b")
    selected = await case.scoped(SkillResourceScope(skill_ids=[str(a["id"])]))
    page = await selected.call("skills.list", {"limit": 1}, "page")
    assert page["total"] == 1 and page["items"][0]["id"] == a["id"]
    assert "content" not in page["items"][0]
    wide = selected.config.model_copy(deep=True)
    wide.permissions.skill_scope = SkillResourceScope(mode="tenant")
    with pytest.raises(DomainError) as denied:
        await AgentSkillGateway(case.database, case.settings).run("skills.get", {"skill_id": str(b["id"])}, "other", selected.claim, wide)
    assert denied.value.code == "SKILL_SCOPE_FORBIDDEN"
    narrow = case.config.model_copy(deep=True)
    narrow.permissions.skill_scope = SkillResourceScope(skill_ids=[str(a["id"])])
    gateway = AgentSkillGateway(case.database, case.settings)
    assert (await gateway.run("skills.list", {}, "narrow", case.claim, narrow))["total"] == 1
    with pytest.raises(DomainError) as digest_conflict:
        await gateway.run("skills.list", {}, "narrow", case.claim, case.config)
    assert digest_conflict.value.code == "TOOL_IDEMPOTENCY_CONFLICT"
    empty = await case.scoped(SkillResourceScope())
    assert (await empty.call("skills.list", {}, "empty"))["total"] == 0


async def test_receipt_flush_failure_rolls_back_asset_revision_and_audit(skill_gateway_case):
    case = skill_gateway_case
    def reject_receipt(session, flush_context, instances):
        if any(isinstance(row, AgentToolReceipt) and row.run_id == case.claim.internal_id and row.tool_call_id == "fail" for row in session.new):
            raise DomainError("SYNTHETIC_RECEIPT_FAILURE", "合成回执保存失败")
    event.listen(Session, "before_flush", reject_receipt)
    try:
        with pytest.raises(DomainError) as error:
            await case.call("skills.create", {"name": "应回滚", "content": "正文"}, "fail")
        assert error.value.code == "SYNTHETIC_RECEIPT_FAILURE"
    finally:
        event.remove(Session, "before_flush", reject_receipt)
    async with case.database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AgentAsset).where(AgentAsset.tenant_id == case.actor.tenant_id, AgentAsset.kind == AssetKinds.SKILL)) == 0
        assert await session.scalar(select(func.count()).select_from(AgentAssetRevision).join(AgentAsset).where(AgentAsset.tenant_id == case.actor.tenant_id, AgentAsset.kind == AssetKinds.SKILL)) == 0
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(AuditRecord.tenant_id == case.actor.tenant_id, AuditRecord.action == "agent_asset.skill.create")) == 0
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(AgentToolReceipt.run_id == case.claim.internal_id, AgentToolReceipt.tool_call_id == "fail")) == 0


async def test_cross_tenant_and_revoked_identity_cannot_reuse_receipt(skill_gateway_case):
    case = skill_gateway_case
    foreign = await persisted_actor(case.database, ActorFixtureOptions(tenant_id=f"foreign-skill-{new_id()}", username="foreign-skill"))
    async with case.database.sessions() as session:
        asset = await AgentAssetService(session, case.settings).create_skill(CreateSkillCommand(name="外租户", content="private"), foreign)
    with pytest.raises(DomainError) as denied:
        await case.call("skills.get", {"skill_id": str(asset["id"])}, "foreign")
    assert denied.value.code == "ASSET_NOT_FOUND"
    arguments: JsonObject = {}
    await case.call("skills.list", arguments, "saved")
    stale = replace(case.claim, context=replace(case.claim.context, attempt_token="expired"))
    with pytest.raises(DomainError) as stale_error:
        await AgentSkillGateway(case.database, case.settings).run("skills.list", arguments, "saved", stale, case.config)
    assert stale_error.value.code == "STALE_ATTEMPT"
    async with case.database.sessions.begin() as session:
        await session.execute(update(Identity).where(Identity.id == case.actor.internal_id).values(enabled=False))
    with pytest.raises(DomainError) as revoked:
        await case.call("skills.list", arguments, "saved")
    assert revoked.value.code == "IDENTITY_REVOKED"


@pytest.mark.parametrize("tool_name", ["skills.update", "skills.delete"])
async def test_existing_asset_mutation_rolls_back_when_receipt_fails(skill_gateway_case, tool_name):
    """更新和删除不能在回执写入失败时留下新版、停用、删除标记或审计。"""
    case = skill_gateway_case
    first = await case.call("skills.create", {"name": "回滚前", "content": "原正文"}, "initial")
    identifier = str(first["id"])
    arguments: JsonObject = {"skill_id": identifier, "expected_revision": 1}
    arguments.update({"name": "回滚后", "content": "新正文", "enabled": False}
                     if tool_name == "skills.update" else {"reason": "合成删除回滚测试"})

    def reject_receipt(session, flush_context, instances):
        if any(isinstance(row, AgentToolReceipt) and row.run_id == case.claim.internal_id
               and row.tool_call_id == "fail-mutation" for row in session.new):
            raise DomainError("SYNTHETIC_RECEIPT_FAILURE", "合成回执保存失败")

    event.listen(Session, "before_flush", reject_receipt)
    try:
        with pytest.raises(DomainError) as rejected:
            await case.call(tool_name, arguments, "fail-mutation")
        assert rejected.value.code == "SYNTHETIC_RECEIPT_FAILURE"
    finally:
        event.remove(Session, "before_flush", reject_receipt)
    async with case.database.sessions() as session:
        assets = AgentAssetService(session, case.settings)
        assert await assets.describe(await assets.get(identifier, AssetKinds.SKILL, case.actor)) == first
        assert await session.scalar(select(func.count()).select_from(AgentAssetRevision).join(AgentAsset).where(
            AgentAsset.uid == identifier)) == 1
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.tenant_id == case.actor.tenant_id, AuditRecord.resource_id == identifier)) == 1
        assert await session.scalar(select(func.count()).select_from(AgentToolReceipt).where(
            AgentToolReceipt.run_id == case.claim.internal_id, AgentToolReceipt.tool_call_id == "fail-mutation")) == 0


async def test_disabled_profile_cannot_reuse_successful_receipt(skill_gateway_case):
    """固定内容不能绕过当前 Profile 撤权，已有成功回执也必须拒绝。"""
    case = skill_gateway_case
    await case.call("skills.list", {}, "before-disabled")
    async with case.database.sessions.begin() as session:
        await session.execute(update(AgentProfile).where(
            AgentProfile.uid == case.claim.bundle["profile_id"],
            AgentProfile.tenant_id == case.actor.tenant_id).values(enabled=False))
    with pytest.raises(DomainError) as rejected:
        await case.call("skills.list", {}, "before-disabled")
    assert rejected.value.code == "AGENT_DISABLED"


async def test_profile_publish_rejects_create_without_tenant_scope(skill_gateway_case):
    case = skill_gateway_case
    config = case.config.model_copy(deep=True)
    config.permissions.skill_scope = SkillResourceScope()
    with pytest.raises(DomainError) as rejected:
        await accepted_agent_run((case.database, case.settings, case.actor), config, scenario="invalid-skill-create")
    assert rejected.value.code == "AGENT_RESOURCE_DENIED"


class SkillCrudModel(ScriptedModel):
    """只替换模型传输，实际工具及持久化仍走 SDK/Factory/网关/ORM。"""

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        replies = {message.tool_call_id: json.loads(str(message.content))
                   for message in messages if isinstance(message, ToolMessage)}
        arguments: JsonObject
        if "create-skill" not in replies:
            name, identifier = "skills_create", "create-skill"
            arguments = {"name": "SDK 技能", "content": "第一版"}
        elif "update-skill" not in replies:
            name, identifier = "skills_update", "update-skill"
            arguments = {"skill_id": str(replies["create-skill"]["id"]), "expected_revision": 1, "content": "第二版"}
        elif "read-history" not in replies:
            name, identifier = "skills_get", "read-history"
            arguments = {"skill_id": str(replies["create-skill"]["id"]), "revision": 1}
        else:
            assert replies["update-skill"]["revision"] == 2
            assert replies["read-history"]["config"]["content"] == "第一版"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="已保存新修订并读取原历史"))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[
            {"name": name, "args": arguments, "id": identifier}]))])


async def test_real_sdk_dispatch_creates_updates_and_reads_exact_history(skill_gateway_case):
    case = skill_gateway_case
    parent = await accepted_agent_run((case.database, case.settings, case.actor), case.config, scenario="skill-sdk")
    runtime = Runtime(case.database, case.settings)
    persistence = await AgentPersistenceFactory(PersistenceOptions(database_url=case.settings.database_url)).open()
    try:
        await AgentWorker(case.database, case.settings, runtime, persistence, model_override=SkillCrudModel()).execute(parent.uid)
        result = await ConversationService(case.database, case.settings).get_run(parent.uid, case.actor)
        assert result["status"] == "SUCCEEDED", result
        async with case.database.sessions() as session:
            receipts = (await session.scalars(select(AgentToolReceipt).where(AgentToolReceipt.run_id == parent.id))).all()
        assert {row.tool_call_id for row in receipts} == {"create-skill", "update-skill", "read-history"}
    finally:
        await persistence.close()
        await runtime.close()
