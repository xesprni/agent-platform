"""真实 MySQL/HTTP 验证计划报告的受审计读取与服务身份私有隔离。"""

from collections.abc import AsyncIterator

import httpx
import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor
from sqlalchemy import select, update
from test_schedules import scheduled as scheduled

from agent_platform.api.app import create_app
from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentConfig,
    CreateAgentCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
)
from agent_platform.modules.agents.tools.rules import RuleToolGateway
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import CreateIdentityCommand, Permission
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.schemas import CompleteRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.schedules.models import Schedule, ScheduleTrigger
from agent_platform.modules.schedules.schemas import (
    CreateScheduleCommand,
    ManualTriggerCommand,
    ScheduleReportQuery,
)
from agent_platform.modules.schedules.service import ScheduleService
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def analysis(scheduled) -> AsyncIterator[tuple]:
    """经生产服务创建计划与 Agent run，运行结果通过真实 fencing/完成服务保存。"""
    database, settings, actor, policy = scheduled
    settings = settings.model_copy(update={"bootstrap_tenant_id": actor.tenant_id})
    async with database.sessions() as session:
        connection = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="计划报告测试模型",
                base_url="https://model.invalid/v1",
                model_ids=["analysis"],
                credential=ModelCredential(api_key="test-only"),
            ),
            actor,
        )
        config = AgentConfig(
            model=RequestModelSelection(connection_id=str(connection["id"]), model_id="analysis")
        )
        config.permissions.policy_ids = [policy.uid]
        config.tools.builtin = ["rules.create_draft", "rules.check", "rules.submit_review"]
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(
            CreateAgentCommand(name="定时分析测试", config=config), actor
        )
        await profiles.publish(str(profile["id"]), 1, actor)
    schedules = ScheduleService(database, settings)
    command = CreateScheduleCommand(
        name="报告权限测试",
        target_kind="AGENT_ANALYSIS",
        schedule_type="interval",
        interval_seconds=3600,
        enabled=False,
        parameters={"profile_id": profile["id"], "policy_id": policy.uid},
    )
    schedule = await schedules.create(command, actor)
    trigger = await schedules.trigger(
        str(schedule["id"]), ManualTriggerCommand(idempotency_key=new_id()), actor
    )
    assert trigger["status"] == "ACCEPTED", trigger
    run_id = str(trigger["run_id"])
    runs = RunService(database, settings)
    claim = await runs.claim(run_id, kind="AGENT")
    assert claim is not None
    gateway = RuleToolGateway(database, settings, PolicyRunner())
    draft = await gateway.run(
        "rules.create_draft",
        {
            "policy_id": policy.uid,
            "base_version": 1,
            "bundle": {"schema_version": 2, "graph": {"nodes": [{"id": "result", "kind": "output"}]}},
        },
        "report-draft",
        claim,
        config,
    )
    for name in ("rules.check", "rules.submit_review"):
        await gateway.run(
            name,
            {"change_id": draft["id"], "expected_revision": 1},
            "report-" + name,
            claim,
            config,
        )
    await runs.complete(
        claim,
        CompleteRunCommand(
            result={"content": "分析报告：建议调整阈值，草稿已送人工审核。"},
            trace=[{"private": "原始工具证据"}],
            bundle_digest=claim.bundle_digest,
        ),
    )
    query = ScheduleReportQuery(schedule_id=str(schedule["id"]), trigger_id=str(trigger["id"]))
    yield database, settings, actor, schedules, query, run_id, draft, command


async def test_report_http_permissions_audit_and_generic_run_privacy(analysis):
    database, settings, actor, schedules, query, run_id, draft, _ = analysis
    key_admin = await persisted_actor(
        database,
        ActorFixtureOptions(
            tenant_id=actor.tenant_id, username="report-key-admin", is_admin=True
        ),
    )
    async with database.sessions() as session:
        identities = IdentityService(session, settings)
        manager = await identities.create(
            CreateIdentityCommand(
                username="report-manager",
                kind="service",
                permissions={Permission.READ, Permission.EDIT, Permission.DATA_READ},
            ),
            key_admin,
        )
        key = (await identities.issue_key(manager.id, key_admin))["api_key"]
    app = create_app(settings)
    url = f"/admin/riskcenter/schedules/{query.schedule_id}/triggers/{query.trigger_id}/report"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer " + key},
        ) as client,
    ):
        result = await client.get(url)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["status"] == "SUCCEEDED"
        assert body["artifacts"] == [] and body["artifacts_truncated"] is False
        assert body["result"]["content"].startswith("分析报告")
        assert body["drafts"] == [
            {
                "id": draft["id"],
                "policy_id": draft["policy_id"],
                "revision": 1,
                "status": "IN_REVIEW",
            }
        ]
        assert not body["drafts_truncated"]
        assert set(body) == {
            "schedule_id",
            "trigger_id",
            "schedule_revision",
            "run_id",
            "status",
            "result",
            "error_code",
            "drafts",
            "drafts_truncated",
            "artifacts",
            "artifacts_truncated",
        }
        for suffix in ("", "/trace", "/snapshots"):
            assert (await client.get(f"/admin/riskcenter/runs/{run_id}{suffix}")).status_code == 404
        assert (await client.post(f"/admin/riskcenter/runs/{run_id}/cancel")).status_code == 404
        for permissions in (
            [Permission.READ, Permission.DATA_READ],
            [Permission.READ, Permission.EDIT],
            [Permission.EDIT, Permission.DATA_READ],
        ):
            async with database.sessions.begin() as session:
                await session.execute(
                    update(Identity)
                    .where(Identity.id == manager.internal_id)
                    .values(permissions=permissions)
                )
            denied = await client.get(url)
            assert denied.status_code == 403, denied.text
    async with database.sessions() as session:
        reads = (
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.resource_id == query.schedule_id,
                    AuditRecord.action == "schedule.report.read",
                )
            )
        ).all()
        assert len(reads) == 1
        assert reads[0].actor_id == manager.internal_id
        assert reads[0].payload == {"trigger_id": query.trigger_id, "run_id": run_id}
    with pytest.raises(DomainError) as denied:
        await schedules.report(query, actor.model_copy(update={"tenant_id": new_id()}))
    assert denied.value.status_code == 404


async def test_report_requires_exact_trigger_and_schedule_service_owner(analysis):
    database, settings, admin, schedules, query, run_id, _, command = analysis
    other = await schedules.create(command, admin)
    with pytest.raises(DomainError) as mismatch:
        await schedules.report(
            ScheduleReportQuery(schedule_id=str(other["id"]), trigger_id=query.trigger_id), admin
        )
    assert mismatch.value.code == "SCHEDULE_REPORT_NOT_FOUND"
    # 即使触发引用被错误地指向别的计划分析，也不能借触发 ID 读取另一个服务身份。
    other_trigger = await schedules.trigger(
        str(other["id"]), ManualTriggerCommand(idempotency_key=new_id()), admin
    )
    async with database.sessions.begin() as session:
        await session.execute(
            update(ScheduleTrigger)
            .where(ScheduleTrigger.uid == query.trigger_id)
            .values(run_id=await session.scalar(select(Run.id).where(Run.uid == other_trigger["run_id"])))
        )
    with pytest.raises(DomainError) as wrong_owner:
        await schedules.report(query, admin)
    assert wrong_owner.value.status_code == 404
    async with database.sessions.begin() as session:
        await session.execute(
            update(ScheduleTrigger)
            .where(ScheduleTrigger.uid == query.trigger_id)
            .values(run_id=await session.scalar(select(Run.id).where(Run.uid == run_id)))
        )
        row = await session.scalar(select(Schedule).where(Schedule.uid == query.schedule_id))
        row.definition = {**row.definition, "target_kind": "RULE_EVALUATION"}
    assert (await schedules.report(query, admin)).run_id == run_id
