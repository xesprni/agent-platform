"""真实MySQL验证基本信息、live可见性、旧协议事实和超过100修订的采用。"""
from copy import deepcopy

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from runtime_fixtures import extension_by_uid, human_access_token
from sqlalchemy import select
from test_agent_worker import ScriptedModel, start
from test_agent_worker import environment as environment

from agent_platform.adapters.agent_runtime.access import RuntimeAssetAccess
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.config_loader import AgentConfigLoader
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AdoptProfileRevisionCommand,
    AgentBasicOptions,
    AgentListQuery,
    AgentVersionQuery,
    CreateThreadCommand,
    SendMessageCommand,
    ThreadListQuery,
    UpdateAgentCommand,
)
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.schemas import CreateScheduleCommand, ScheduleParameters
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


async def peer(environment):
    """同租户具相同能力的另一身份，验证private不是单纯权限位。"""
    database, _, _, _, owner = environment
    actor = await persisted_actor(database, ActorFixtureOptions(uid=new_id(), tenant_id=owner.tenant_id, username=new_id(), permissions=owner.permissions))
    return actor


async def revise(environment, profile_id, *, visibility=None, basic=None):
    database, settings, _, _, actor = environment
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        profile = await service.get(profile_id, actor)
        config = AgentConfigLoader.load((await service.revision(profile, profile.revision)).config).config
        if basic is not None:
            config.basic = basic
            config.permissions.policy_ids = [basic.default_policy_id] if basic.default_policy_id else []
        result = await service.update(profile_id, UpdateAgentCommand(
            expected_revision=profile.revision, config=config, visibility=visibility), actor)
        return result


async def test_private_is_live_for_catalog_threads_runs_model_tools_and_final_commit(environment):
    database, settings, runtime, persistence, owner = environment
    conversations, owner_thread, accepted = await start(environment, tools=["rules.list"])
    await conversations.cancel(accepted["id"], owner)
    other = await peer(environment)
    thread = await conversations.create(CreateThreadCommand(profile_id=owner_thread["profile_id"]), other)
    run = await conversations.send(thread["id"], SendMessageCommand(content="shared", idempotency_key="peer"), other)
    claim = await RunService(database, settings).claim(run["id"], kind="AGENT")
    config = AgentConfigLoader.load(claim.bundle["config"]).config
    await RuntimeAssetAccess(database, settings, claim).authorize()
    changed = await revise(environment, owner_thread["profile_id"], visibility="private")
    assert changed["owner_id"] == owner.id and changed["visibility"] == "private"
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        assert (await service.list(other, AgentListQuery()))["total"] == 0
        for request in (service.get(owner_thread["profile_id"], other),
                        service.versions(owner_thread["profile_id"], other),
                        service.version(owner_thread["profile_id"], 1, other)):
            with pytest.raises(DomainError) as error:
                await request
            assert error.value.status_code == 404
    assert (await conversations.list(ThreadListQuery(), other))["total"] == 0
    for request in (
        conversations.get_run(run["id"], other),
        conversations.send(thread["id"], SendMessageCommand(content="blocked", idempotency_key="late"), other),
        RunService(database, settings).get(run["id"], other),
        RuntimeAssetAccess(database, settings, claim).credential(str(claim.bundle["model"]["id"]), "model"),
        RuleToolGateway(database, settings, runtime.policy_runner).run("rules.list", {}, "blocked", claim, config),
        AgentWorker(database, settings, runtime, persistence)._complete(claim, {"content": "late"}, "late"),
    ):
        with pytest.raises(DomainError) as error:
            await request
        assert error.value.status_code == 404
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == run["id"]))
        assert row.result is None
        assert (await AgentProfileService(session, settings).list(owner, AgentListQuery()))["total"] == 1
    # private不给拥有者自动EXECUTE；保持用户显式能力边界。
    with pytest.raises(DomainError) as denied:
        await conversations.create(CreateThreadCommand(profile_id=owner_thread["profile_id"]),
                                   owner.model_copy(update={"permissions": frozenset({"read"})}))
    assert denied.value.code == "FORBIDDEN"


async def test_default_policy_scenario_scope_and_thread_idempotency(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, existing, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    async with database.sessions() as session:
        policy = await RuleService(session, settings).create_policy(CreatePolicyCommand(name="默认策略", scenario=new_id()), actor)
    updated = await revise(environment, existing["profile_id"], basic=AgentBasicOptions(scenario="business.analysis", default_policy_id=policy.uid))
    async with database.sessions() as session:
        await AgentProfileService(session, settings).publish(existing["profile_id"], updated["revision"], actor)
    first = await conversations.create(CreateThreadCommand(profile_id=existing["profile_id"]), actor)
    second = await conversations.create(CreateThreadCommand(profile_id=existing["profile_id"]), actor)
    assert first["policy_context"] == {"policy_id": policy.uid, "change_id": None, "expected_revision": None}
    command = SendMessageCommand(content="按默认策略分析", idempotency_key="same-key")
    one = await conversations.send(first["id"], command, actor)
    two = await conversations.send(second["id"], command, actor)
    assert one["id"] != two["id"] and (await conversations.send(first["id"], command, actor))["id"] == one["id"]
    async with database.sessions() as session:
        row = await session.scalar(select(Run).where(Run.uid == one["id"]))
        assert row.scenario == "business.analysis" and row.policy_id == policy.id
    await AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel()).execute(one["id"])
    output = await conversations.get_run(one["id"], actor)
    assert output["status"] == "SUCCEEDED", output
    assert "business.analysis" in output["result"]["content"] and policy.uid in output["result"]["content"]
    # 显式采用不把默认上下文强塞进已经创建的空上下文会话。
    adopted = await conversations.adopt_profile_revision(existing["id"], AdoptProfileRevisionCommand(
        expected_profile_revision=1, revision=2, reason="采用基本信息的新修订"), actor)
    assert adopted["policy_context"] is None
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        config = AgentConfigLoader.load(updated["config"]).config
        config.permissions.policy_ids = []
        bad = await service.update(existing["profile_id"], UpdateAgentCommand(expected_revision=2, config=config), actor)
        with pytest.raises(DomainError) as denied:
            await service.publish(existing["profile_id"], bad["revision"], actor)
        assert denied.value.code == "AGENT_RESOURCE_DENIED"


async def test_private_profile_cannot_delegate_schedule_identity(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    await revise(environment, thread["profile_id"], visibility="private")
    with pytest.raises(DomainError) as denied:
        await ScheduleService(database, settings).create(CreateScheduleCommand(
            name="不能隐式委托", target_kind="AGENT_ANALYSIS", schedule_type="interval", interval_seconds=60,
            parameters=ScheduleParameters(profile_id=thread["profile_id"])), actor)
    assert denied.value.code == "AGENT_PRIVATE_SCHEDULE"


async def test_old_raw_digest_is_readable_but_no_new_run_or_upgrade(environment):
    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    async with database.sessions.begin() as session:
        revision = await session.scalar(select(AgentProfileRevision).where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == thread["profile_id"]).scalar_subquery(), AgentProfileRevision.revision == 1))
        raw = deepcopy(revision.config)
        raw.pop("basic")
        raw.pop("schema_version")
        revision.config = raw
        revision.schema_version = 1
        revision.digest = digest({"config": raw, "dependency_bindings": revision.dependency_bindings})
        original_digest = revision.digest
    with pytest.raises(DomainError) as rejected:
        await conversations.send(thread["id"], SendMessageCommand(content="拒绝旧格式", idempotency_key="legacy"), actor)
    assert rejected.value.code == "AGENT_SCHEMA_UNSUPPORTED"
    async with database.sessions() as session:
        old = await AgentProfileService(session, settings).version(thread["profile_id"], 1, actor)
        assert old["config"] == raw and old["digest"] == original_digest
    assert (await conversations.list(ThreadListQuery(), actor))["items"][0]["input_mode"] is None


async def test_more_than_100_revisions_are_reachable_and_adoptable(environment):
    database, settings, _, _, actor = environment
    conversations, thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], actor)
    async with database.sessions.begin() as session:
        original = await session.scalar(select(AgentProfileRevision).where(AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == thread["profile_id"]).scalar_subquery(), AgentProfileRevision.revision == 1))
        for number in range(2, 115):
            session.add(AgentProfileRevision(profile_id=original.profile_id, revision=number, schema_version=4,
                config=deepcopy(original.config), digest=original.digest, dependency_bindings=deepcopy(original.dependency_bindings),
                creator_id=actor.internal_id, published=number % 3 == 0))
    async with database.sessions() as session:
        service = AgentProfileService(session, settings)
        page = await service.versions(thread["profile_id"], actor, AgentVersionQuery(offset=30, limit=30, published=True))
        assert page["total"] == 39 and page["items"][-1]["revision"] == 1
        assert (await service.versions(thread["profile_id"], actor, AgentVersionQuery()))["total"] == 114
        assert (await service.version(thread["profile_id"], 3, actor))["published"] is True
    # r3已超出最近100，但事实已发布且依赖清单有效，可以明确采用。
    adopted = await conversations.adopt_profile_revision(thread["id"], AdoptProfileRevisionCommand(
        expected_profile_revision=1, revision=3, reason="选择超过最近一百项的旧版本"), actor)
    assert adopted["profile_revision"] == 3
    with pytest.raises(DomainError) as rejected:
        await conversations.adopt_profile_revision(thread["id"], AdoptProfileRevisionCommand(
            expected_profile_revision=3, revision=2, reason="不能采用从未发布的修订"), actor)
    assert rejected.value.code == "AGENT_NOT_PUBLISHED"


async def test_latest_waiting_checkpoint_resumes_original_snapshot_after_new_revision_saved(environment):
    """真实图中断后保存新业务修订，恢复仍消费原最新版格式快照和批准绑定。"""
    from agent_platform.modules.agents.schemas import ResumeAgentCommand

    database, settings, runtime, persistence, actor = environment
    conversations, thread, accepted = await start(environment, tools=["rules.publish"])
    await conversations.cancel(accepted["id"], actor)
    async with database.sessions.begin() as session:
        revision = await session.scalar(select(AgentProfileRevision).where(
            AgentProfileRevision.profile_id == select(AgentProfile.id).where(AgentProfile.uid == thread["profile_id"]).scalar_subquery(), AgentProfileRevision.revision == 1))
        raw = deepcopy(revision.config)
        revision.config = raw
        revision.schema_version = 4
        revision.digest = digest({"config": raw, "dependency_bindings": revision.dependency_bindings})
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="旧协议中断", idempotency_key="old-wait"), actor)
    worker = AgentWorker(database, settings, runtime, persistence, model_override=ScriptedModel(action="rules_publish"))
    await worker.execute(accepted["id"])
    assert (await conversations.get_run(accepted["id"], actor))["status"] == "WAITING_APPROVAL"
    async with database.sessions() as session:
        original = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        raw_bundle, raw_digest = deepcopy(original.bundle), original.bundle_digest
    await revise(environment, thread["profile_id"], basic=AgentBasicOptions(scenario="new.scenario"))
    await conversations.resume(accepted["id"], ResumeAgentCommand(decision="reject"), actor)
    await worker.execute(accepted["id"])
    result = await conversations.get_run(accepted["id"], actor)
    assert result["status"] == "SUCCEEDED", result
    async with database.sessions() as session:
        restored = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        assert restored.bundle == raw_bundle and restored.bundle_digest == raw_digest
        assert "new.scenario" not in result["result"]["content"]


async def test_unbound_legacy_evidence_is_read_only_and_partial_links_fail_closed(environment):
    """只有两个归属来源都不存在时保留旧证据读取；任一关联不完整不能获得访问。"""
    from agent_platform.modules.runs.schemas import GenericRunCommand

    database, settings, _, _, actor = environment
    service = RunService(database, settings)
    orphan = await service.submit_generic(GenericRunCommand(kind="AGENT", mode="CHAT", request_id=new_id(),
        scenario="legacy", payload={}, snapshot={}), actor)
    assert (await service.get(orphan.uid, actor)).id == orphan.id
    with pytest.raises(DomainError):
        await service.resume(orphan.uid, actor, 60)
    with pytest.raises(DomainError):
        await service.cancel(orphan.uid, actor)
    conversations, _, accepted = await start(environment)
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        saved = deepcopy(row.bundle)
        row.bundle = {key: value for key, value in row.bundle.items() if key != "profile_id"}
    with pytest.raises(DomainError) as missing_bundle:
        await service.get(accepted["id"], actor)
    assert missing_bundle.value.status_code == 404
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Run).where(Run.uid == accepted["id"]))
        row.bundle = saved
        extension = await extension_by_uid(session, accepted["id"])
        await session.delete(extension)
    with pytest.raises(DomainError) as missing_link:
        await service.get(accepted["id"], actor)
    assert missing_link.value.status_code == 404


async def test_http_profile_and_run_projections_share_live_visibility(environment):
    """真实Bearer身份经过HTTP访问版本、trace别名、graph、attempts，不能走旧入口旁路。"""
    import httpx

    from agent_platform.api.app import create_app

    database, settings, _, _, owner = environment
    conversations, owner_thread, accepted = await start(environment)
    await conversations.cancel(accepted["id"], owner)
    other = await peer(environment)
    thread = await conversations.create(CreateThreadCommand(profile_id=owner_thread["profile_id"]), other)
    accepted = await conversations.send(thread["id"], SendMessageCommand(content="自己的运行", idempotency_key="api"), other)
    settings = settings.model_copy(update={"bootstrap_tenant_id": other.tenant_id})
    key = {"api_key": await human_access_token(database, settings, other)}
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Authorization": "Bearer " + str(key["api_key"])}
    ) as client:
        profile_id, run_id = owner_thread["profile_id"], accepted["id"]
        response = await client.get(f"/admin/riskcenter/agents/{profile_id}/versions?published=true&offset=0&limit=1")
        assert response.status_code == 200 and response.json()["total"] == 1
        await revise(environment, profile_id, visibility="private")
        for path in [f"/admin/riskcenter/agents/{profile_id}", f"/admin/riskcenter/agents/{profile_id}/versions/1",
                     f"/admin/riskcenter/agents/{profile_id}/versions?published=true", f"/admin/riskcenter/agent-runs/{run_id}",
                     f"/admin/riskcenter/agent-runs/{run_id}/events", f"/admin/riskcenter/runs/{run_id}", f"/admin/riskcenter/runs/{run_id}/trace",
                     f"/admin/riskcenter/risk/evaluations/{run_id}/trace", f"/admin/riskcenter/runs/{run_id}/graph", f"/admin/riskcenter/runs/{run_id}/attempts"]:
            denied = await client.get(path)
            assert denied.status_code == 404, (path, denied.text)
        # 私有配置元数据也不通过列表暴露。
        assert (await client.get("/admin/riskcenter/agents")).json()["total"] == 0
