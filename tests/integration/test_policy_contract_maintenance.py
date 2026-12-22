"""真实MySQL验证定向契约维护：原子修订/归档、并发幂等与历史正文保留。"""

import asyncio
import copy
import json
from pathlib import Path

import pytest
from maintenance_fixtures import maintenance_core as maintenance_core
from sqlalchemy import select
from test_core import bundle
from test_core import core as core

from agent_platform.bootstrap.database import new_id, utcnow
from agent_platform.modules.changes.models import Change, ChangeStatus
from agent_platform.modules.changes.schemas import RejectCommand, RevisionCommand, SaveChangeCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.contract_maintenance import (
    ContractMaintenanceScope,
    PolicyContractMaintenanceService,
)
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.runs.models import Run, RunSnapshot, RunStatus
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


def legacy_source():
    """静态旧来源用于验证归档，不经过当前模型。"""
    return json.loads(Path("tests/fixtures/legacy_policy_bundle.json").read_text())


@pytest.fixture
async def maintenance(maintenance_core):
    database, settings, actor = maintenance_core
    pure = bundle()
    pure["schema_version"] = 1
    pure["graph"]["nodes"][0]["kind"] = "feature"
    external = legacy_source()
    policy_id, converted_id, archive_id, published_id, version_id, run_id = [
        new_id() for _ in range(6)
    ]
    async with database.sessions.begin() as session:
        policy = Policy(
            uid=policy_id,
            tenant_id=actor.tenant_id,
            name="旧开发策略",
            scenario=new_id(),
            active_version=1,
        )
        session.add(policy)
        await session.flush()
        changes = []
        for identifier, raw, status, revision in [
            (converted_id, pure, ChangeStatus.DRAFT, 3),
            (archive_id, external, ChangeStatus.DRAFT, 1),
            (published_id, pure, ChangeStatus.PUBLISHED, 1),
        ]:
            change = Change(
                uid=identifier,
                tenant_id=actor.tenant_id,
                policy_id=policy.id,
                revision=revision,
                status=status,
                base_version=1,
                bundle=raw,
                content_digest=digest(raw),
                check_report={"old": True},
                created_by=actor.internal_id,
            )
            session.add(change)
            changes.append(change)
        await session.flush()
        version = PolicyVersion(
            tenant_id=actor.tenant_id,
            policy_id=policy.id,
            version=1,
            bundle=pure,
            content_digest=digest(pure),
            change_id=changes[2].id,
        )
        session.add(version)
        run = Run(
            uid=run_id,
            tenant_id=actor.tenant_id,
            client_id=actor.internal_id,
            actor_id=actor.internal_id,
            kind="SIMULATION",
            mode="SIMULATION",
            scenario=new_id(),
            request_id=new_id(),
            input_digest=digest({}),
            policy_id=policy.id,
            candidate_change_id=changes[1].id,
            candidate_revision=1,
            bundle=external,
            bundle_digest=digest(external),
            inputs={},
            status=RunStatus.SUCCEEDED,
            deadline=utcnow(),
            as_of_time=utcnow(),
            next_attempt_at=utcnow(),
            result={"count": 42},
        )
        session.add(run)
        await session.flush()
        version_id = version.id
        session.add(
            RunSnapshot(
                run_id=run.id,
                snapshot_key="old-consumed",
                attempt=1,
                payload={"value": {"count": 42}, "status": "OK"},
            )
        )
    service = PolicyContractMaintenanceService(database, settings, "local-test-environment")
    scope = ContractMaintenanceScope(
        change_ids=[converted_id, archive_id],
        deactivate_policy_ids=[policy_id],
        reason="仅转换可证明等价的开发草稿",
    )
    manifest = await service.plan(scope, actor)
    return (
        database,
        settings,
        actor,
        service,
        manifest,
        (converted_id, archive_id, published_id, version_id, run_id),
        pure,
        external,
    )


async def test_atomic_current_revision_archive_deactivation_and_concurrent_idempotence(maintenance):
    database, settings, actor, service, manifest, ids, pure, external = maintenance
    converted_id, archive_id, published_id, version_id, run_id = ids
    first, repeated = await asyncio.gather(
        service.apply(manifest, actor), service.apply(manifest, actor)
    )
    assert {bool(first.get("already_applied")), bool(repeated.get("already_applied"))} == {
        False,
        True,
    }
    async with database.sessions() as session:
        converted = await session.scalar(select(Change).where(Change.uid == converted_id))
        archived = await session.scalar(select(Change).where(Change.uid == archive_id))
        published = await session.scalar(select(Change).where(Change.uid == published_id))
        version = await session.get(PolicyVersion, version_id)
        history = await session.scalar(select(Run).where(Run.uid == run_id))
        snapshot = await session.scalar(
            select(RunSnapshot).where(
                RunSnapshot.run_id.in_(select(Run.id).where(Run.uid == run_id))
            )
        )
        policy = await session.get(Policy, converted.policy_id)
        assert policy.active_version is None
        assert converted.revision == 4 and converted.status == ChangeStatus.DRAFT
        assert converted.base_version is None and converted.check_report is None
        assert converted.content_digest == digest(converted.bundle)
        PolicyCompiler().compile_snapshot(converted.bundle)
        assert archived.status == ChangeStatus.ARCHIVED and archived.revision == 1
        assert archived.bundle == external and archived.content_digest == digest(external)
        assert archived.check_report == {"old": True}
        assert published.bundle == pure and published.status == ChangeStatus.PUBLISHED
        assert published.content_digest == version.content_digest == digest(pure)
        assert version.bundle == pure
        assert history.bundle == external and history.bundle_digest == digest(external)
        assert history.result == {"count": 42}
        assert snapshot.payload == {"value": {"count": 42}, "status": "OK"}
        with pytest.raises(DomainError) as rejected:
            await RuleService(session, settings).save(
                archive_id, SaveChangeCommand(expected_revision=1, bundle=converted.bundle), actor
            )
        assert rejected.value.code == "CHANGE_ARCHIVED"
        with pytest.raises(DomainError):
            await RuleService(session, settings).check(
                archive_id, RevisionCommand(expected_revision=1), actor
            )


async def test_plan_drift_rolls_back_all_modifications(maintenance):
    database, _, actor, service, manifest, ids, _, _ = maintenance
    async with database.sessions.begin() as session:
        changed = await session.scalar(select(Change).where(Change.uid == ids[1]))
        changed.revision += 1
    with pytest.raises(DomainError) as conflict:
        await service.apply(manifest, actor)
    assert conflict.value.code == "MAINTENANCE_CONFLICT"
    async with database.sessions() as session:
        converted = await session.scalar(select(Change).where(Change.uid == ids[0]))
        policy = await session.get(Policy, converted.policy_id)
        assert converted.revision == 3 and converted.bundle["schema_version"] == 1
        assert policy.active_version == 1


async def test_other_tenant_and_environment_cannot_reuse_manifest(maintenance):
    _, _, actor, service, manifest, _, _, _ = maintenance
    foreign = actor.model_copy(update={"tenant_id": "other-tenant"})
    with pytest.raises(DomainError) as denied:
        await service.apply(manifest, foreign)
    assert denied.value.code == "MAINTENANCE_ENVIRONMENT_MISMATCH"
    tampered = copy.deepcopy(manifest)
    tampered.environment_digest = "another-instance"
    with pytest.raises(DomainError):
        await service.apply(tampered, actor)


async def test_old_check_and_reject_do_not_write_new_report_or_revision(maintenance):
    database, settings, actor, _, _, ids, _, _ = maintenance
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        with pytest.raises(DomainError) as rejected:
            await rules.check(ids[0], RevisionCommand(expected_revision=3), actor)
        assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    async with database.sessions.begin() as session:
        row = await session.scalar(select(Change).where(Change.uid == ids[0]))
        assert row.check_report == {"old": True} and row.revision == 3
        row.status = ChangeStatus.IN_REVIEW
    async with database.sessions() as session:
        with pytest.raises(DomainError) as rejected:
            await RuleService(session, settings).reject(
                ids[0], RejectCommand(expected_revision=3, reason="拒绝旧契约测试"), actor
            )
        assert rejected.value.code == "POLICY_CONTRACT_UNSUPPORTED"
    async with database.sessions() as session:
        row = await session.scalar(select(Change).where(Change.uid == ids[0]))
        assert row.status == ChangeStatus.IN_REVIEW and row.revision == 3
        assert row.check_report == {"old": True}
