"""隔离MySQL验证删除后的执行/权限边界；不扫描或修改其他租户资源。"""

import asyncio

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import func, select
from test_agent_configuration import configured
from test_core import core as core
from test_core import evaluation, published

from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.agents.assets import AgentAssetService, AssetKinds
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.management import AgentManagementService
from agent_platform.modules.agents.management_schemas import DeleteAgentCommand, DeleteAssetCommand
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateSkillCommand,
    CreateThreadCommand,
    MCPBinding,
    MCPConnectionCommand,
    SendMessageCommand,
    SkillBinding,
    UpdateAgentCommand,
)
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.schemas import DeletePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.schemas import CreateScheduleCommand, ManualTriggerCommand
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_accepted_rule_continues_frozen_snapshot_after_delete(core):
    database, settings, actor = core
    policy, _ = await published(core)
    runs = RunService(database, settings)
    accepted = await runs.submit(evaluation(policy.scenario), actor)
    async with database.sessions() as session:
        await RuleService(session, settings).delete_policy(policy.uid,
            DeletePolicyCommand(expected_active_version=1, reason="先接受再删除隔离测试"), actor)
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(accepted.uid)
        finished = await runs.get(accepted.uid, actor)
        assert finished.status == RunStatus.SUCCEEDED and finished.result == {"score": 1}
    finally:
        await runtime.close()


@pytest.mark.parametrize("kind", (AssetKinds.MODEL, AssetKinds.MCP, AssetKinds.SKILL))
async def test_deleted_fixed_dependency_refuses_new_snapshot_and_live_calls(core, kind):
    database, settings, actor = core
    profile, model, config = await configured(core)
    target_id = model["id"]
    async with database.sessions() as session:
        assets = AgentAssetService(session, settings)
        if kind == AssetKinds.MCP:
            target = await assets.create_mcp(MCPConnectionCommand(
                name="删除绑定MCP", url="https://never-contact.invalid/mcp", allowed_tools=["echo"]), actor)
            target_id = target["id"]
            config.tools.mcp_connections = [MCPBinding(connection_id=target_id, allowed_tools=["echo"])]
        if kind == AssetKinds.SKILL:
            target = await assets.create_skill(CreateSkillCommand(name="删除绑定Skill", content="# 隔离测试"), actor)
            target_id = target["id"]
            config.skills = [SkillBinding(skill_id=target_id, revision=1)]
        profiles = AgentProfileService(session, settings)
        updated = await profiles.update(profile["id"], UpdateAgentCommand(expected_revision=1, config=config), actor)
        await profiles.publish(profile["id"], updated["revision"], actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="固定依赖", idempotency_key=new_id()), actor)
    claim = await RunService(database, settings).claim(accepted["id"], kind="AGENT")
    async with database.sessions() as session:
        await AgentAssetService(session, settings).delete(target_id, kind,
            DeleteAssetCommand(expected_revision=1, reason="依赖删除隔离测试"), actor)
    access = RuntimeAssetAccess(database, settings, claim)
    with pytest.raises(DomainError) as denied:
        if kind == AssetKinds.SKILL:
            await access.authorize()
        else:
            await access.credential(target_id, kind)
    assert denied.value.code == ("ASSET_DISABLED" if kind == AssetKinds.SKILL else "ASSET_DELETED")
    async with database.sessions() as session:
        profiles = AgentProfileService(session, settings)
        current = await profiles.get(profile["id"], actor)
        assert (await profiles.version(profile["id"], 2, actor))["published"]
        with pytest.raises(DomainError) as snapshot:
            await profiles.snapshot(current, 2, actor)
        assert snapshot.value.code == "ASSET_DELETED"
    # 空会话只绑定Profile修订，真正接受消息时才解析完整依赖快照。
    empty_thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    with pytest.raises(DomainError) as new_message:
        await conversations.send(empty_thread["id"], SendMessageCommand(content="禁止接受", idempotency_key=new_id()), actor)
    assert new_message.value.code == "ASSET_DELETED"
    assert (await conversations.messages(empty_thread["id"], actor, 0, 10))["total"] == 0


async def test_delete_http_permissions_private_scope_kind_and_repeat_receipt(core):
    database, settings, actor = core
    profile, model, config = await configured(core)
    policy, _ = await published(core)
    async with database.sessions() as session:
        await AgentProfileService(session, settings).update(profile["id"],
            UpdateAgentCommand(expected_revision=1, config=config, visibility="private"), actor)
    app = create_app(settings)
    app.state.database = database
    current = actor.model_copy(update={"permissions": frozenset({Permission.READ})})
    app.dependency_overrides[get_actor] = lambda: current
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        for path, cas in (
            (f"/admin/riskcenter/agents/{profile['id']}", {"expected_revision": 2}),
            (f"/admin/riskcenter/model-connections/{model['id']}", {"expected_revision": 1}),
            (f"/admin/riskcenter/policies/{policy.uid}", {"expected_active_version": 1}),
        ):
            response = await client.request("DELETE", path, json={**cas, "reason": "无管理权限隔离测试"})
            assert response.status_code == 403
        current = await persisted_actor(
            database, ActorFixtureOptions(tenant_id=actor.tenant_id, username="other-owner")
        )
        response = await client.request("DELETE", f"/admin/riskcenter/agents/{profile['id']}",
            json={"expected_revision": 2, "reason": "非拥有者私有资源测试"})
        assert response.status_code == 404
        current = actor
        wrong_kind = await client.request("DELETE", f"/admin/riskcenter/mcp-connections/{model['id']}",
            json={"expected_revision": 1, "reason": "错误资产类型隔离测试"})
        assert wrong_kind.status_code == 404
        path = f"/admin/riskcenter/agents/{profile['id']}"
        command = {"expected_revision": 2, "reason": "确认删除私有Agent测试"}
        first = await client.request("DELETE", path, json=command)
        second = await client.request("DELETE", path, json=command)
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert first.json()["revision"] == 2 and first.json()["active_revision"] == 1
        assert first.json()["deleted_at"] is not None
        assert (await client.get(path)).status_code == 200
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(AuditRecord).where(
            AuditRecord.resource_id == profile["id"], AuditRecord.action == "agent.delete")) == 1


@pytest.mark.parametrize("coordinate_index_wait", [False, True])
async def test_send_and_profile_delete_serialize_final_acceptance(
    core, monkeypatch, coordinate_index_wait
):
    database, settings, actor = core
    profile, _, _ = await configured(core)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    profile_locked = asyncio.Event()
    deletion_requested = asyncio.Event()
    snapshot = AgentProfileService.snapshot

    async def snapshot_while_delete_waits(self, selected, revision_number, selected_actor, debug=False):
        # send 已按数字主键锁 Profile；让公开 UID 删除先进入等待，再继续最终快照锁。
        # 旧实现会在此按 UID 唯一索引重锁，形成 PRIMARY→UID / UID→PRIMARY 反序。
        profile_locked.set()
        await deletion_requested.wait()
        await asyncio.sleep(0.05)
        return await snapshot(self, selected, revision_number, selected_actor, debug=debug)

    if coordinate_index_wait:
        monkeypatch.setattr(AgentProfileService, "snapshot", snapshot_while_delete_waits)

    async def send():
        try:
            return await conversations.send(thread["id"], SendMessageCommand(content="并发接受", idempotency_key="race"), actor)
        except DomainError as error:
            return error

    async def remove():
        if coordinate_index_wait:
            await profile_locked.wait()
            deletion_requested.set()
        async with database.sessions() as session:
            return await AgentManagementService(session, settings).delete(profile["id"],
                DeleteAgentCommand(expected_revision=1, reason="并发删除Agent隔离测试"), actor)

    async with asyncio.timeout(10):
        acceptance, deletion = await asyncio.gather(send(), remove())
    assert deletion["deleted_at"] is not None
    if isinstance(acceptance, DomainError):
        assert acceptance.code == "AGENT_DELETED"
        assert (await conversations.messages(thread["id"], actor, 0, 10))["total"] == 0
    else:
        receipt = await conversations.send(thread["id"], SendMessageCommand(content="并发接受", idempotency_key="race"), actor)
        assert receipt["id"] == acceptance["id"]
    with pytest.raises(DomainError) as new_thread:
        await conversations.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    assert new_thread.value.code == "AGENT_DELETED"


async def test_schedule_create_enable_and_trigger_recheck_deleted_policy(core):
    database, settings, actor = core
    policy, _ = await published(core)
    schedules = ScheduleService(database, settings)
    definition = CreateScheduleCommand(name="隔离规则计划", target_kind="RULE_EVALUATION",
        schedule_type="interval", interval_seconds=3600, parameters={"business_id": "validation-business", "policy_id": policy.uid})
    schedule = await schedules.create(definition, actor)
    command = ManualTriggerCommand(idempotency_key="before-delete")
    accepted = await schedules.trigger(schedule["id"], command, actor)
    await RunService(database, settings).cancel(accepted["run_id"], actor)
    async with database.sessions() as session:
        await RuleService(session, settings).delete_policy(policy.uid,
            DeletePolicyCommand(expected_active_version=1, reason="计划目标删除隔离测试"), actor)
    assert (await schedules.trigger(schedule["id"], command, actor))["id"] == accepted["id"]
    failed = await schedules.trigger(schedule["id"], ManualTriggerCommand(idempotency_key="after-delete"), actor)
    assert failed["status"] == "BLOCKED" and failed["details"]["error"]["code"] == "POLICY_DELETED"
    await schedules.set_enabled(schedule["id"], False, actor)
    for action in (schedules.set_enabled(schedule["id"], True, actor), schedules.create(definition, actor)):
        with pytest.raises(DomainError) as unavailable:
            await action
        assert unavailable.value.code == "POLICY_DELETED"
