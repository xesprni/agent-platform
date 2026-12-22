"""真实 MySQL 验证配置维护：原位升级发布输入、候选修订和审计原子性。"""

import copy
from datetime import UTC, datetime

import pytest
from maintenance_fixtures import maintenance_core as maintenance_core
from sqlalchemy import select
from test_core import bundle, published
from test_core import core as core

from agent_platform.modules.changes.models import Change, ChangeStatus, Publication, Review
from agent_platform.modules.changes.schemas import CreateChangeCommand, SaveChangeCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.policies.business_id_maintenance import (
    BusinessIdMaintenanceScope,
    BusinessIdSampleScope,
    PolicyBusinessIdMaintenanceService,
    with_sample_business_ids,
)
from agent_platform.modules.policies.compiler import PolicyCompiler
from agent_platform.modules.policies.models import Policy, PolicyVersion
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.modules.runs.models import Run, RunStatus
from agent_platform.modules.runs.schemas import CompleteRunCommand, EvaluationCommand
from agent_platform.modules.runs.service import RunService
from agent_platform.modules.runs.snapshots import DbSnapshotStore
from agent_platform.orchestration.policy_runner import PolicyRunner
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


async def test_maintenance_upgrades_exact_versions_and_candidates_without_rewriting_evidence(
    maintenance_core,
) -> None:
    database, settings, actor = maintenance_core
    policy, publication = await published(maintenance_core)
    runs = RunService(database, settings)
    run = await runs.submit(
        EvaluationCommand(
            request_id="before-maintenance",
            business_id="order-before-maintenance",
            scenario=policy.scenario,
            subject_id="person",
            event_time=datetime(2026, 10, 27, tzinfo=UTC),
            data={},
        ),
        actor,
    )
    async with database.sessions() as session:
        version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        change = await session.get(Change, publication.change_id)
        review = await session.scalar(select(Review).where(Review.change_id == change.id))
        version_id, change_id, review_id = version.id, change.uid, review.id
        old_digest = version.content_digest
        old_review_digest = review.content_digest
        old_publication_digest = publication.content_digest
        old_run_bundle = copy.deepcopy(run.bundle)
        old_run_inputs = copy.deepcopy(run.inputs)
        old_revision = change.revision
    service = PolicyBusinessIdMaintenanceService(database, "isolated-maintenance-test")
    scope = BusinessIdMaintenanceScope(
        version_ids=[f"{policy.uid}:1"], change_ids=[change_id], reason="未上线合成验证输入升级"
    )
    manifest = await service.plan(scope, actor)
    assert len(manifest.versions) == len(manifest.changes) == 1
    receipt = await service.apply(manifest, actor)
    assert receipt["versions_updated"] == receipt["changes_updated"] == 1
    repeated = await service.apply(manifest, actor)
    assert repeated["already_applied"] is True
    async with database.sessions() as session:
        updated_version = await session.get(PolicyVersion, version_id)
        updated_change = await session.scalar(select(Change).where(Change.uid == change_id))
        assert updated_version.version == 1
        assert updated_version.content_digest != old_digest
        assert updated_version.content_digest == digest(updated_version.bundle)
        updated_digest = updated_version.content_digest
        assert "business_id" in updated_version.bundle["input_schema"]["required"]
        assert (await session.get(Policy, policy.id)).active_version == 1
        assert updated_change.revision == old_revision + 1
        assert updated_change.status == ChangeStatus.DRAFT
        assert updated_change.check_report is None
        assert (await session.get(Review, review_id)).content_digest == old_review_digest
        assert (
            await session.get(Publication, publication.id)
        ).content_digest == old_publication_digest
        original_run = await session.get(Run, run.id)
        assert original_run.bundle == old_run_bundle and original_run.bundle_digest == old_digest
        assert original_run.inputs == old_run_inputs
    empty = await service.plan(scope, actor)
    assert empty.versions == [] and empty.changes == []

    accepted = await runs.submit(
        EvaluationCommand(
            request_id="after-maintenance",
            business_id="order-after-maintenance",
            scenario=policy.scenario,
            subject_id="person",
            event_time=datetime(2026, 10, 27, tzinfo=UTC),
            data={},
        ),
        actor,
    )
    assert accepted.bundle_digest == updated_digest != old_digest
    assert accepted.inputs["business_id"] == "order-after-maintenance"
    claim = await runs.claim(accepted.uid)
    assert claim is not None
    plan = PolicyCompiler().compile_snapshot(claim.bundle, claim.bundle_digest)
    outcome = await PolicyRunner().evaluate(
        plan,
        claim.inputs,
        claim.context,
        DbSnapshotStore(database, claim, settings.payload_max_bytes),
    )
    await runs.complete(
        claim,
        CompleteRunCommand(
            result=outcome.result,
            trace=outcome.trace,
            bundle_digest=outcome.bundle_digest,
        ),
    )
    completed = await runs.get(accepted.uid, actor)
    assert completed.status == RunStatus.SUCCEEDED
    assert completed.bundle_digest == updated_digest
    assert completed.result == {"score": 1}


async def test_maintenance_detects_drift_and_rolls_back_whole_batch(maintenance_core) -> None:
    database, settings, actor = maintenance_core
    policy, _ = await published(maintenance_core)
    async with database.sessions() as session:
        version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        version_id, original_bundle, original_digest = (
            version.id,
            copy.deepcopy(version.bundle),
            version.content_digest,
        )
        draft = await RuleService(session, settings).create(
            policy.uid, CreateChangeCommand(bundle=bundle(), base_version=1), actor
        )
        change_id = draft.uid
    service = PolicyBusinessIdMaintenanceService(database, "isolated-maintenance-test")
    manifest = await service.plan(
        BusinessIdMaintenanceScope(
            version_ids=[f"{policy.uid}:1"], change_ids=[change_id], reason="并发漂移原子回滚验证"
        ),
        actor,
    )
    async with database.sessions() as session:
        await RuleService(session, settings).save(
            change_id, SaveChangeCommand(expected_revision=1, bundle=bundle(2)), actor
        )
    with pytest.raises(DomainError) as conflict:
        await service.apply(manifest, actor)
    assert conflict.value.code == "MAINTENANCE_CONFLICT"
    async with database.sessions() as session:
        version = await session.get(PolicyVersion, version_id)
        assert version.bundle == original_bundle and version.content_digest == original_digest
        assert (await session.scalar(select(Change).where(Change.uid == change_id))).revision == 2


async def test_maintenance_manifest_is_bound_to_trusted_tenant_environment_and_human(
    maintenance_core,
) -> None:
    database, _, actor = maintenance_core
    policy, _ = await published(maintenance_core)
    async with database.sessions() as session:
        version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        assert version is not None
    scope = BusinessIdMaintenanceScope(version_ids=[f"{policy.uid}:1"], reason="可信范围维护验证")
    service = PolicyBusinessIdMaintenanceService(database, "environment-a")
    manifest = await service.plan(scope, actor)
    foreign = actor.model_copy(update={"tenant_id": "foreign-maintenance-tenant"})
    with pytest.raises(DomainError) as invisible:
        await service.plan(scope, foreign)
    assert invisible.value.status_code == 404
    with pytest.raises(DomainError) as mismatch:
        await service.apply(manifest, foreign)
    assert mismatch.value.code == "MAINTENANCE_ENVIRONMENT_MISMATCH"
    with pytest.raises(DomainError) as environment:
        await PolicyBusinessIdMaintenanceService(database, "environment-b").apply(manifest, actor)
    assert environment.value.code == "MAINTENANCE_ENVIRONMENT_MISMATCH"
    with pytest.raises(DomainError) as machine:
        await service.plan(scope, actor.model_copy(update={"kind": "service"}))
    assert machine.value.code == "HUMAN_MAINTENANCE_REQUIRED"


def fixed_requirements() -> JsonObject:
    """维护测试合成样例，业务结论为固定断言而非维护脚本生成。"""
    return {
        "fixed_samples_required": True,
        "historical_replay_required": True,
        "minimum_replay_samples": 2,
        "minimum_replay_coverage": 0.9,
        "fixed_samples": [
            {"id": "sample-a", "inputs": {"amount": 10}, "expected_result": {"score": 1}}
        ],
    }


async def test_sample_maintenance_updates_policy_gate_inputs_without_touching_original_run(
    maintenance_core,
) -> None:
    database, settings, actor = maintenance_core
    policy, _ = await published(maintenance_core)
    source = await RunService(database, settings).submit(
        EvaluationCommand(
            request_id="source-before-sample-maintenance",
            business_id="original-order",
            scenario=policy.scenario,
            subject_id="person",
            event_time=datetime(2026, 10, 27, tzinfo=UTC),
            data={"amount": 10},
        ),
        actor,
    )
    requirements = fixed_requirements()
    async with database.sessions.begin() as session:
        target = await session.get(Policy, policy.id)
        target.check_requirements = requirements
    service = PolicyBusinessIdMaintenanceService(database, "sample-maintenance-test")
    scope = BusinessIdMaintenanceScope(
        samples=[
            BusinessIdSampleScope(
                policy_id=policy.uid,
                business_ids={"sample-a": "sample-order-0001"},
            )
        ],
        reason="固定合成样例补充显式业务编号",
    )
    manifest = await service.plan(scope, actor)
    assert len(manifest.policies) == 1 and not manifest.versions and not manifest.changes
    assert manifest.policies[0].before == requirements
    receipt = await service.apply(manifest, actor)
    assert receipt["sample_policies_updated"] == 1
    async with database.sessions() as session:
        policy_row = await session.get(Policy, policy.id)
        assert policy_row.check_requirements == with_sample_business_ids(
            requirements, {"sample-a": "sample-order-0001"}
        )
        original = await session.get(Run, source.id)
        assert original.inputs == source.inputs
        assert original.business_id == "original-order"
    assert (await service.plan(scope, actor)).policies == []


async def test_tampered_sample_expectation_rolls_back_version_upgrade_in_same_batch(
    maintenance_core,
) -> None:
    database, _, actor = maintenance_core
    policy, _ = await published(maintenance_core)
    requirements = fixed_requirements()
    async with database.sessions.begin() as session:
        target = await session.get(Policy, policy.id)
        target.check_requirements = requirements
        version = await session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
        )
        version_id, before_digest = version.id, version.content_digest
    service = PolicyBusinessIdMaintenanceService(database, "sample-maintenance-test")
    manifest = await service.plan(
        BusinessIdMaintenanceScope(
            version_ids=[f"{policy.uid}:1"],
            samples=[
                BusinessIdSampleScope(
                    policy_id=policy.uid,
                    business_ids={"sample-a": "sample-order-0001"},
                )
            ],
            reason="样例期望结果篡改整批回滚验证",
        ),
        actor,
    )
    replacement = copy.deepcopy(manifest.policies[0].replacement)
    samples = replacement["fixed_samples"]
    assert isinstance(samples, list) and isinstance(samples[0], dict)
    samples[0]["expected_result"] = {"score": 999}
    tampered = manifest.model_copy(
        update={"policies": [manifest.policies[0].model_copy(update={"replacement": replacement})]}
    )
    with pytest.raises(DomainError) as invalid:
        await service.apply(tampered, actor)
    assert invalid.value.code == "MAINTENANCE_CONFLICT"
    async with database.sessions() as session:
        assert (await session.get(Policy, policy.id)).check_requirements == requirements
        assert (await session.get(PolicyVersion, version_id)).content_digest == before_digest
