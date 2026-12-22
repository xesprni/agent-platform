"""真实MySQL验证流程筛选、状态CAS、暂停接受边界和日志租户隔离。"""

import asyncio

import httpx
import pytest
from sqlalchemy import func, select
from test_core import core as core
from test_core import evaluation, published

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.audit.models import AuditRecord
from agent_platform.modules.changes.schemas import CreatePolicyCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.policies.lifecycle import WorkflowStatus
from agent_platform.modules.policies.management import WorkflowManagement, WorkflowStateCommand
from agent_platform.modules.runs.models import RunStatus
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


def command(*, paused: bool = True, revision: int = 1) -> WorkflowStateCommand:
    return WorkflowStateCommand(
        expected_revision=revision,
        expected_active_version=1,
        paused=paused,
        reason="验证流程状态切换",
    )


async def test_pause_blocks_new_acceptance_preserves_running_and_audits(core):
    database, settings, actor = core
    policy, _ = await published(core)
    runs = RunService(database, settings)
    original = evaluation(policy.scenario)
    accepted = await runs.submit(original, actor)
    async with database.sessions() as session:
        row = await WorkflowManagement(session, settings).set_state(policy.uid, command(), actor)
        assert row.active_version == 1 and row.paused and row.lifecycle_revision == 2
        assert WorkflowStatus.of(row) == WorkflowStatus.PAUSED
    # 对已接受请求的幂等读取不是新的执行，暂停后仍可取回原回执。
    assert (await runs.submit(original, actor)).id == accepted.id
    with pytest.raises(DomainError) as error:
        await runs.submit(evaluation(policy.scenario), actor)
    assert error.value.code == "POLICY_PAUSED"
    for kind in ("RULE", "SCHEDULE"):
        with pytest.raises(DomainError) as error:
            await runs.submit_generic(
                GenericRunCommand(
                    kind=kind,
                    scenario=policy.scenario,
                    policy_id=policy.uid,
                    policy_version=1,
                    request_id=new_id(),
                    business_id="validation-business",
                    payload={"amount": 10},
                    snapshot=accepted.bundle,
                ),
                actor,
            )
        assert error.value.code == "POLICY_PAUSED"
    runtime = Runtime(database, settings)
    try:
        await WorkerExecutor(database, settings, runtime).execute(accepted.uid)
        assert (await runs.get(accepted.uid, actor)).status == RunStatus.SUCCEEDED
    finally:
        await runtime.close()
    async with database.sessions() as session:
        management = WorkflowManagement(session, settings)
        with pytest.raises(DomainError) as conflict:
            await management.set_state(policy.uid, command(paused=False), actor)
        assert conflict.value.code == "REVISION_CONFLICT"
        await session.rollback()
        row = await management.set_state(policy.uid, command(paused=False, revision=2), actor)
        assert WorkflowStatus.of(row) == WorkflowStatus.PUBLISHED and row.lifecycle_revision == 3
        page = await management.operations(policy.uid, actor, limit=100, offset=0)
        actions = [item.action for item in page["items"]]
        assert actions[:2] == ["policy.resume", "policy.pause"]
        assert {"policy.create", "policy.publish", "change.approve"} <= set(actions)
        assert all(not hasattr(item, "payload") for item in page["items"])
    assert (await runs.submit(evaluation(policy.scenario), actor)).status == RunStatus.QUEUED


async def test_pause_concurrency_permission_and_unpublished_guard(core):
    database, settings, actor = core
    policy, _ = await published(core)

    async def update():
        async with database.sessions() as session:
            try:
                await WorkflowManagement(session, settings).set_state(policy.uid, command(), actor)
                return "ok"
            except DomainError as error:
                return error.code

    assert sorted(await asyncio.gather(update(), update())) == ["REVISION_CONFLICT", "ok"]
    async with database.sessions() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(AuditRecord)
                .where(AuditRecord.resource_id == policy.uid, AuditRecord.action == "policy.pause")
            )
            == 1
        )
        management = WorkflowManagement(session, settings)
        viewer = actor.model_copy(update={"permissions": frozenset({Permission.READ})})
        with pytest.raises(DomainError) as error:
            await management.set_state(policy.uid, command(paused=False, revision=2), viewer)
        assert error.value.status_code == 403
        await session.rollback()
        fresh = await RuleService(session, settings).create_policy(
            CreatePolicyCommand(name="未发布", scenario=new_id()), actor
        )
        with pytest.raises(DomainError) as error:
            await management.set_state(fresh.uid, command(), actor)
        assert error.value.code == "POLICY_NOT_PUBLISHED"
        await session.rollback()
        outsider = actor.model_copy(update={"tenant_id": new_id()})
        with pytest.raises(DomainError) as error:
            await management.operations(policy.uid, outsider, limit=10, offset=0)
        assert error.value.status_code == 404


async def test_directory_filters_apply_before_pagination_and_escape_like(core):
    database, settings, actor = core
    tag = new_id()
    async with database.sessions() as session:
        service = RuleService(session, settings)
        for index in range(3):
            await service.create_policy(
                CreatePolicyCommand(
                    name=f"流程%_{tag}-{index}", scenario=f"business-{tag}-{index}"
                ),
                actor,
            )
        await service.create_policy(
            CreatePolicyCommand(name=f"流程xx{tag}", scenario=f"other-{tag}"), actor
        )
    app = create_app(settings)
    app.state.database = database
    app.dependency_overrides[get_actor] = lambda: actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/admin/riskcenter/policies",
            params={"name": "流程%_", "business": f"business-{tag}", "limit": 1, "offset": 1},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == 3 and len(body["items"]) == 1
        assert body["items"][0]["status"] == "UNPUBLISHED"
        assert body["items"][0]["created_at"].endswith("Z")
        policy_id = body["items"][0]["id"]
        assert (
            await client.get(f"/admin/riskcenter/policies/{policy_id}/operations?limit=1")
        ).json()["total"] == 1
        invalid = await client.get("/admin/riskcenter/policies", params={"name": "x" * 161})
        assert invalid.status_code == 422
